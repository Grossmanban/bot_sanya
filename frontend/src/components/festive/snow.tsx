"use client";

import { useMemo } from "react";

/** 09.12: the «New Year mood» — soft snow over the app screens while the owner's switch (`festive_theme`) is on.
 * Thirty flakes of pure CSS: no canvas and no timers, nothing blocks a touch. The places are counted from the
 * index, not from Math.random — the server and the browser draw the same sky, so nothing jumps at hydration.
 * The system's «reduce motion» leaves the sky empty (globals.css). */

const FLAKES = 30;

export function Snow() {
  const flakes = useMemo(() => Array.from({ length: FLAKES }, (_, i) => {
    const part = (n: number) => n - Math.floor(n);
    const a = part(Math.sin(i * 12.9898 + 4.1) * 43758.5453);
    const b = part(Math.sin(i * 78.233 + 1.7) * 12543.123);
    const c = part(Math.sin(i * 3.717 + 9.3) * 23421.631);
    return {
      left: a * 100,               // % of the width
      size: 3 + Math.round(b * 4), // 3–7 px
      delay: -c * 16,              // the sky is already snowing at the first frame
      duration: 10 + b * 10,       // 10–20 s to cross the screen
      sway: 2.4 + c * 2.2,         // one sway, seconds
      opacity: 0.35 + c * 0.45,
    };
  }), []);
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 z-30 overflow-hidden">
      {flakes.map((f, i) => (
        <span key={i} className="snow-fall absolute top-0"
              style={{ left: `${f.left}%`, animationDelay: `${f.delay}s`, animationDuration: `${f.duration}s`, opacity: f.opacity }}>
          <span className="snow-sway block rounded-full bg-sky-300/80 dark:bg-white/80"
                style={{ width: f.size, height: f.size, animationDuration: `${f.sway}s` }} />
        </span>
      ))}
    </div>
  );
}
