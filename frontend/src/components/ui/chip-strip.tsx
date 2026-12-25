"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/** 18.12 (аудит): a horizontal chip strip with a fade hint at the right edge while there is more to scroll,
 * and the active chip (`data-active`) brought into view by scrolling the strip alone — the page never moves.
 * Before, the edge pill just cut off («Анал...», «Обучение...») with no hint that the strip scrolls.
 * 19.12: the same fade at the left edge once the strip is scrolled — content behind is visible too. */
export function ChipStrip({ active, className, innerClassName, tone = "background", whole = false, children }: {
  /** key of the active chip — the strip re-aligns when it changes */
  active?: string | number | null;
  className?: string;
  innerClassName?: string;
  /** what the fades dissolve into: the page (default) or a muted tray the strip sits in (25.12 — the tabs) */
  tone?: "background" | "muted";
  /** 25.12: the strip begins on the edge of a chip, never with a cut one. For the rows next to something that does
   * not scroll (the pinned «Решения») and for tabs in a tray: a cut «…тижения» right after a whole chip read as a
   * glitch. Of the positions that show the active chip whole, the least scrolled one — the chips before it stay
   * in sight when they fit. */
  whole?: boolean;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [fade, setFade] = useState(false);
  const [fadeLeft, setFadeLeft] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => {
      if (!whole) {
        setFade(el.scrollWidth - el.clientWidth - el.scrollLeft > 4);
        setFadeLeft(el.scrollLeft > 4);
        return;
      }
      // `whole`: a fade only where a chip is really cut — not over the whole chip the strip begins with (it looked
      // dissolved at the edge), and not over the empty tail a spacer at the end of the row leaves
      let cut = false;
      let more = false;
      for (const c of Array.from(el.firstElementChild?.children ?? []) as HTMLElement[]) {
        if (c.getAttribute("aria-hidden")) continue;
        const l = c.offsetLeft - el.offsetLeft;
        const r = l + c.offsetWidth;
        if (l < el.scrollLeft - 1 && el.scrollLeft < r - 1) cut = true;
        if (r > el.scrollLeft + el.clientWidth + 4) more = true;
      }
      setFade(more);
      setFadeLeft(cut);
    };
    update();
    el.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update);
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    ro?.observe(el);
    if (el.firstElementChild) ro?.observe(el.firstElementChild);
    return () => {
      el.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
      ro?.disconnect();
    };
  }, [whole]);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const reveal = () => {
      const a = el.querySelector<HTMLElement>("[data-active]");
      if (!a || el.clientWidth === 0) return;
      const pad = whole ? 0 : 16;
      const base = el.offsetLeft;
      const left = a.offsetLeft - base;
      const right = left + a.offsetWidth;
      let x = el.scrollLeft;
      if (left - pad < x) x = Math.max(0, left - pad);
      else if (right + pad > x + el.clientWidth) x = right + pad - el.clientWidth;
      else return;                                                    // already in view — the strip stays
      if (whole) {
        const row = el.firstElementChild;
        let pick = -1;
        for (const c of Array.from(row?.children ?? []) as HTMLElement[]) {
          const s = c.offsetLeft - base;                              // the strip's left edge on this chip's edge
          if (s <= left && right <= s + el.clientWidth) { pick = s; break; }   // in order: the first fit is the least scrolled
        }
        if (pick >= 0) x = pick;
      }
      el.scrollTo({ left: x });
    };
    reveal();
    // the pills change width after the first measure (the real font arrives, the counters come from the server):
    // while the strip settles (four seconds) every content change sets it right again; after that the person
    // scrolls as they like. A hidden pane has no width — the observer fires when the pane is shown.
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(reveal);
    ro?.observe(el);
    if (el.firstElementChild) ro?.observe(el.firstElementChild);
    const until = setTimeout(() => ro?.disconnect(), 4000);
    return () => { clearTimeout(until); ro?.disconnect(); };
  }, [active, whole]);
  return (
    <div className={cn("relative -mx-4 md:mx-0", className)}>
      <div ref={ref} className={cn("no-scrollbar overflow-x-auto px-4 md:px-0", innerClassName)}>{children}</div>
      <div aria-hidden
           className={cn("pointer-events-none absolute inset-y-0 right-0 w-6 transition-opacity duration-200",
                         tone === "muted" ? "bg-gradient-to-l from-muted to-transparent" : "bg-gradient-to-l from-background to-transparent",
                         fade ? "opacity-100" : "opacity-0")} />
      <div aria-hidden
           className={cn("pointer-events-none absolute inset-y-0 left-0 w-6 transition-opacity duration-200",
                         tone === "muted" ? "bg-gradient-to-r from-muted to-transparent" : "bg-gradient-to-r from-background to-transparent",
                         fadeLeft ? "opacity-100" : "opacity-0")} />
    </div>
  );
}
