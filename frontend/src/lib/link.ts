"use client";

import { readSession, writeSession } from "./scroll";

/**
 * A button in the bot opens a place in the app: `…/?open=events&entry=4` (30.10 — event entries are reviewed in
 * «Админ → События»); `…/?open=event&id=4` (10.12 — that very event in «События»: the wheel of fortune is watched
 * here); `…/?open=fund&entry=7` (11.12 — «Админ → Фонд», the top-up task №7 a «Требуется пополнение фонда» message
 * is about). The place is opened once per link: a reload («Обновить страницу») keeps where the person went.
 */
export type LinkTarget = { open: string; entry: number | null; date: string | null; id: number | null };

function parse(): LinkTarget | null {
  if (typeof window === "undefined") return null;
  const q = new URLSearchParams(window.location.search);
  const open = q.get("open");
  return open ? { open, entry: Number(q.get("entry")) || null, date: q.get("date"), id: Number(q.get("id")) || null } : null;
}

/** The link's target the first time this launch sees it, then null. */
export function takeLink(): LinkTarget | null {
  const target = parse();
  if (!target) return null;
  const seen = window.location.search;
  if (readSession("link") === seen) return null;
  writeSession("link", seen);
  return target;
}

/** The entry the link points at (to highlight it), while the app stays on that link. */
export function linkedEntry(open: string): number | null {
  const target = parse();
  return target?.open === open ? target.entry : null;
}

/** 01.12: the day a «Перейти в график» link opens (an approved limit exception). */
export function linkedDate(open: string): string | null {
  const target = parse();
  return target?.open === open ? target.date : null;
}

/** 10.12: the event a bot message opens («Розыгрыш прямо сейчас», «Колесо удачи выбрало вас»), while the app is on that link. */
export function linkedEvent(): number | null {
  const target = parse();
  return target?.open === "event" ? target.id : null;
}

/** 10.12: the duel a bot message opens («Вас вызывают на дуэль», «Дуэль действует»), while the app is on that link. */
export function linkedDuel(): number | null {
  const target = parse();
  return target?.open === "duel" ? target.id : null;
}

/** 11.12: the poll a bot message opens («📊 Пройти опрос», «Результаты опроса»), while the app is on that link. */
export function linkedPoll(): number | null {
  const target = parse();
  return target?.open === "poll" ? target.id : null;
}
