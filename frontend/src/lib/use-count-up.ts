"use client";

import { useLayoutEffect, useRef } from "react";

/** Count-up for the hero numbers (fund balance, LP): writes textContent straight into the node —
 * no React state per frame. Ease-out cubic, 600 ms; under prefers-reduced-motion the final value
 * shows at once. The node keeps tabular figures so the width never jumps. */
export function useCountUp(value: number, format: (n: number) => string = String, duration = 600) {
  const ref = useRef<HTMLSpanElement>(null);
  const shown = useRef(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const from = shown.current;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches || from === value) {
      shown.current = value;
      el.textContent = format(value);
      return;
    }
    let raf = 0;
    const t0 = performance.now();
    const tick = (t: number) => {
      const p = Math.min(1, (t - t0) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      const n = Math.round(from + (value - from) * eased);
      shown.current = n;
      el.textContent = format(n);
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value, format, duration]);
  return ref;
}