"use client";

import { useLayoutEffect, useRef } from "react";
import { Crown } from "lucide-react";
import { type EventRow, type LiveEvent } from "@/lib/api";
import { plural } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Avatar } from "../avatar";

/** The board of an event and the words around it (10.12: its own piece). The profile's «Архив» shows the board
 * of a past event and takes it from here — so the whole «События» screen stays in its lazy piece and out of the
 * first load of the app. */
/** 10.12: how long — «2 ч 10 мин», «45 мин», «3 дня». */
export function duration(min: number): string {
  const h = Math.floor(min / 60);
  const m = min % 60;
  const d = Math.floor(h / 24);
  if (d > 0) return `${d} ${plural(d, "день", "дня", "дней")}${h % 24 ? ` ${h % 24} ч` : ""}`;
  if (h > 0) return m ? `${h} ч ${m} мин` : `${h} ${plural(h, "час", "часа", "часов")}`;
  return `${m} ${plural(m, "минута", "минуты", "минут")}`;
}

/** 10.12: «12 шт./час», «26,7 шт./час» — the result's pace. */
export function paceText(pace: number): string {
  return `${pace.toLocaleString("ru-RU", { maximumFractionDigits: 1 })}\u00a0шт./час`;
}

/** «Гонка до 30 шт., 1 победитель» — worded by the server, with the right case endings. */
export const RULE = (e: LiveEvent) => e.rule;

const MEDAL = ["bg-wait", "bg-off", "bg-[#b0764a]"];
const MEDAL_RING = ["ring-wait", "ring-off", "ring-[#b0764a]"];

/** 10.12: the line under a row — how long the result took and the pace, or that there is none yet. */
function resultLine(r: EventRow, raffle: boolean): string | null {
  if (r.has_result === false) return "ещё нет результата";
  if (r.pace == null) return r.pending ? "заявка на проверке" : r.out ? "попытки закончились" : null;
  const took = r.elapsed_min == null ? "" : r.elapsed_min < 60 ? `за ${r.elapsed_min} мин` : `за ${duration(r.elapsed_min)}`;
  if (raffle) return r.in_raffle ? `дошёл до порога${took ? ` ${took}` : ""} · ${paceText(r.pace)}` : "до порога не дошёл";
  return `${took ? `${took} · ` : ""}${paceText(r.pace)}`;
}

/** Live board: rows slide to their new places (FLIP) when the order changes. The first three wear medals. */
export function Leaderboard({ event }: { event: LiveEvent }) {
  const rows = useRef(new Map<number, HTMLLIElement>());
  const last = useRef(new Map<number, number>());
  const top = Math.max(1, ...event.leaderboard.map((r) => r.score));
  const raffle = event.mode === "raffle";
  useLayoutEffect(() => {
    rows.current.forEach((el, id) => {
      // the place is taken inside the list (`offsetTop`, the list is the reference): the screen's coordinates used to
      // be taken, so after a scroll every redraw slid the rows by the scroll's length — and while the wheel turns
      // the card is redrawn every second (10.12)
      const y = el.offsetTop;
      const prev = last.current.get(id);
      if (prev !== undefined && prev !== y) {
        el.animate([{ transform: `translateY(${prev - y}px)` }, { transform: `translateY(0)` }], { duration: 450, easing: "cubic-bezier(.2,.8,.2,1)" });
      }
      last.current.set(id, y);
    });
  });
  return (
    <ol className="relative space-y-2">
      {event.leaderboard.map((r) => {
        const line = resultLine(r, raffle);
        const none = r.has_result === false;
        const medal = r.place <= 3 && r.score > 0;
        return (
          <li key={r.user_id} ref={(el) => { if (el) rows.current.set(r.user_id, el); else rows.current.delete(r.user_id); }}
              className={cn("rounded-2xl px-3 py-2.5", r.winner ? "bg-wait-soft" : none ? "bg-muted/30" : "bg-muted/50", r.out && "opacity-50")}>
            <div className="flex items-center gap-3">
              {medal ? (
                <span className="relative shrink-0">
                  <Avatar user={{ name: r.name }} className={cn("size-9 rounded-full text-xs ring-2", MEDAL_RING[r.place - 1])} />
                  <span className={cn("absolute -right-1 -bottom-1 grid size-4 place-items-center rounded-full font-display text-[10px] font-semibold text-white", MEDAL[r.place - 1])}>
                    {r.place}
                  </span>
                </span>
              ) : (
                <span className="grid size-7 shrink-0 place-items-center rounded-lg bg-card font-display text-sm font-semibold">{r.place}</span>
              )}
              <span className="min-w-0 flex-1 truncate font-medium">
                {r.winner && <Crown className="mr-1 inline size-4 text-wait" />}
                {!r.winner && r.in_raffle && <span className="mr-1.5 text-xs font-semibold text-go">в колесе · </span>}
                {r.short_name ?? r.name}
              </span>
              <span className="font-display font-semibold tabular">{r.score}</span>
            </div>
            {(!raffle || r.score > 0) && (
              <div className="mt-2 flex h-1.5 overflow-hidden rounded-full bg-card">
                <span className="h-full bg-primary transition-all duration-500" style={{ width: `${(r.confirmed / top) * 100}%` }} />
                <span className="h-full bg-primary/30 transition-all duration-500" style={{ width: `${(Math.max(0, r.score - r.confirmed) / top) * 100}%` }} />
              </div>
            )}
            {line && <p className={cn("mt-1.5 text-xs tabular", none ? "text-muted-foreground/70" : "text-muted-foreground")}>{line}</p>}
          </li>
        );
      })}
    </ol>
  );
}
