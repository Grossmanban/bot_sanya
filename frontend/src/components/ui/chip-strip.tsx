"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";

/** 18.12 (аудит): a horizontal chip strip with a fade hint at the right edge while there is more to scroll,
 * and the active chip (`data-active`) brought into view by scrolling the strip alone — the page never moves.
 * Before, the edge pill just cut off («Анал...», «Обучение...») with no hint that the strip scrolls.
 * 19.12: the same fade at the left edge once the strip is scrolled — content behind is visible too. */
export function ChipStrip({ active, className, innerClassName, children }: {
  /** key of the active chip — the strip re-aligns when it changes */
  active?: string | number | null;
  className?: string;
  innerClassName?: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [fade, setFade] = useState(false);
  const [fadeLeft, setFadeLeft] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => {
      setFade(el.scrollWidth - el.clientWidth - el.scrollLeft > 4);
      setFadeLeft(el.scrollLeft > 4);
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
  }, []);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const reveal = () => {
      const a = el.querySelector<HTMLElement>("[data-active]");
      if (!a || el.clientWidth === 0) return;
      const pad = 16;
      const left = a.offsetLeft - el.offsetLeft;
      if (left - pad < el.scrollLeft) el.scrollTo({ left: Math.max(0, left - pad) });
      else if (left + a.offsetWidth + pad > el.scrollLeft + el.clientWidth)
        el.scrollTo({ left: left + a.offsetWidth + pad - el.clientWidth });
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
  }, [active]);
  return (
    <div className={cn("relative -mx-4 md:mx-0", className)}>
      <div ref={ref} className={cn("no-scrollbar overflow-x-auto px-4 md:px-0", innerClassName)}>{children}</div>
      <div aria-hidden
           className={cn("pointer-events-none absolute inset-y-0 right-0 w-6 bg-gradient-to-l from-background to-transparent transition-opacity duration-200",
                         fade ? "opacity-100" : "opacity-0")} />
      <div aria-hidden
           className={cn("pointer-events-none absolute inset-y-0 left-0 w-6 bg-gradient-to-r from-background to-transparent transition-opacity duration-200",
                         fadeLeft ? "opacity-100" : "opacity-0")} />
    </div>
  );
}
