"use client";

import { ChevronRight, Trophy } from "lucide-react";
import { plural } from "@/lib/format";

/** 25.12 (ТЗ «Меньше кнопок», решение владельца 6): the way to «События» from «График» — the screen has no tab of
 * its own in the bottom menu any more. Its own lazy piece: the first load carries only the condition, and the card
 * itself comes when there is something to show (a live event, a duel or a poll). */
export function EventsEntry({ events, onOpen }: {
  events: { events: number; duels: number; polls: number }; onOpen: () => void;
}) {
  return (
    <button type="button" onClick={onOpen}
            className="press row-in flex w-full items-center gap-4 rounded-3xl bg-card p-5 text-left shadow-lift md:px-6">
      <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-go-soft text-go">
        <Trophy className="size-5" strokeWidth={1.8} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block font-semibold">
          {events.events > 0 ? "Идёт событие" : events.duels > 0 ? "Ждёт дуэль" : "Ждёт опрос"}
        </span>
        <span className="block text-sm text-muted-foreground">
          {[
            events.events > 0 ? `${events.events} ${plural(events.events, "событие", "события", "событий")}` : "",
            events.duels > 0 ? `${events.duels} ${plural(events.duels, "дуэль", "дуэли", "дуэлей")}` : "",
            events.polls > 0 ? `${events.polls} ${plural(events.polls, "опрос", "опроса", "опросов")}` : "",
          ].filter(Boolean).join(" · ")}
        </span>
      </span>
      <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
    </button>
  );
}
