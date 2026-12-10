"use client";

import { useEffect, useRef } from "react";

/**
 * Where the person was: the open tab / admin section and how far down each one was scrolled.
 * Kept in sessionStorage, so it survives a reload of the Mini App («Обновить страницу» in Telegram)
 * and coming back to a minimized app, but a fresh launch starts from the schedule.
 */

const SCROLL_KEY = "scroll-v1";

export function readSession(key: string): string | null {
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writeSession(key: string, value: string) {
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    /* storage blocked: nothing is remembered */
  }
}

function positions(): Record<string, number> {
  try {
    return JSON.parse(readSession(SCROLL_KEY) ?? "{}") as Record<string, number>;
  } catch {
    return {};
  }
}

let active: string | null = null; // the screen whose position is being tracked
let restoring = false; // our own scrolling while the content loads is not the person's position
let restoringStop: (() => void) | null = null; // the restore in progress — scrollTop() ends it

/** Call right before switching screens: the last bit of scrolling is kept even within the debounce. */
export function rememberScroll() {
  if (active) save(active);
}

function save(key: string, y = window.scrollY) {
  // only the screen being watched is written: the others stay mounted in their panes (10.12) and must not
  // take somebody else's scrolling for their own position
  if (restoring || active !== key) return;
  writeSession(SCROLL_KEY, JSON.stringify({ ...positions(), [key]: Math.round(y) }));
}

/** 10.12: a second tap on the open tab — to the top of the screen. The position being brought back ends at
 * once (it would pull the page back down), and the top becomes the remembered position of this screen. */
export function scrollTop() {
  restoringStop?.();
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  window.scrollTo({ top: 0, behavior: still ? "auto" : "smooth" });
  if (active) save(active, 0);
}

/** Content arrives after the switch (skeleton → data): hold the position while the page keeps changing
 * its height (up to ~5 s), and let go at once when the person scrolls themselves. Returns a cancel function. */
function restore(key: string): () => void {
  const y = positions()[key] ?? 0;
  const apply = () => window.scrollTo({ top: Math.min(y, Math.max(0, document.documentElement.scrollHeight - window.innerHeight)) });
  apply();
  if (y === 0) return () => {};
  restoring = true;
  const observer = new ResizeObserver(apply);
  observer.observe(document.body);
  const events = ["wheel", "touchstart", "keydown"] as const;
  const stop = () => {
    restoring = false;
    observer.disconnect();
    clearTimeout(timer);
    events.forEach((e) => window.removeEventListener(e, stop));
    if (restoringStop === stop) restoringStop = null;
  };
  restoringStop = stop;
  events.forEach((e) => window.addEventListener(e, stop, { passive: true }));
  const timer = setTimeout(stop, 5000);
  return stop;
}

/** Remember and bring back the scroll position of one screen (`key`: a tab, or an admin section).
 * 10.12: `enabled` is false while the screen is hidden in its pane (lib/panes) — then it neither writes nor
 * scrolls, and on showing again it takes back its own place. The browser throws the page to the top the moment
 * the content of the leaving screen shrinks, so the position is kept from the last scroll event, not read here. */
export function useScrollMemory(key: string, enabled = true) {
  const last = useRef(0);
  useEffect(() => {
    if (!enabled) return;
    last.current = 0;
    active = key;
    const cancel = restore(key);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onScroll = () => {
      last.current = window.scrollY;
      clearTimeout(timer);
      timer = setTimeout(() => save(key, last.current), 120);
    };
    // the app may be closed or minimized at any moment: write the position right away then
    const onHide = () => document.visibilityState === "hidden" && save(key, last.current);
    window.addEventListener("scroll", onScroll, { passive: true });
    document.addEventListener("visibilitychange", onHide);
    window.addEventListener("pagehide", onHide);
    return () => {
      save(key, last.current);
      if (active === key) active = null;
      cancel();
      clearTimeout(timer);
      window.removeEventListener("scroll", onScroll);
      document.removeEventListener("visibilitychange", onHide);
      window.removeEventListener("pagehide", onHide);
    };
  }, [key, enabled]);
}
