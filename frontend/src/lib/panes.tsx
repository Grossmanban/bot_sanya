"use client";

import { createContext, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { cn } from "./utils";

/**
 * 10.12: a screen opened once stays in the page while the app is open — hidden, not thrown away — so a
 * half-written mailing, the payouts master or an open person's card survive switching tabs and sections.
 * Before, every switch unmounted the screen and it started from scratch (the customer: «чтобы не слетало»).
 * The screen is passed to the pane only while the pane is the open one; the pane keeps the last it was given.
 */
export const PaneContext = createContext<{ active: boolean; again: number }>({ active: true, again: 0 });

/** Is the person looking at this screen right now? Polls and the camera stop in a hidden pane. */
export function usePaneActive(): boolean {
  return useContext(PaneContext).active;
}

export function Pane({ active, className, children }: { active: boolean; className?: string; children: ReactNode }) {
  const kept = useRef<ReactNode>(null);
  if (active) kept.current = children;
  // how many times the pane was shown again after being hidden — `useLoad` refreshes a screen by it
  const [again, setAgain] = useState(0);
  const ref = useRef<HTMLDivElement>(null);
  const was = useRef(active);
  useEffect(() => {
    if (active && !was.current) setAgain((n) => n + 1);
    was.current = active;
  }, [active]);
  // the same enter animation as a fresh screen has — restarted on the element, for a remount would lose the state
  useEffect(() => {
    const el = ref.current;
    if (!active || !el) return;
    el.classList.remove("screen-in");
    void el.offsetWidth;
    el.classList.add("screen-in");
  }, [active]);
  const ctx = useMemo(() => ({ active, again }), [active, again]);
  return (
    <PaneContext.Provider value={ctx}>
      <div ref={ref} hidden={!active} className={cn("screen-in", className)}>{kept.current}</div>
    </PaneContext.Provider>
  );
}
