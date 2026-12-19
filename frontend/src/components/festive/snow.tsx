"use client";

import { useMemo } from "react";

/** 09.12/19.12: soft snow over the app screens while the owner's snow switch (`snow_enabled`) is on — its own
 * toggle, independent of the New Year theme. Twenty-eight flakes of pure CSS: no canvas and no timers, nothing
 * blocks a touch. The places are counted from the index, not from Math.random — the server and the browser draw
 * the same sky, so nothing jumps at hydration. Three depths: near flakes are larger and brighter, far ones are
 * smaller, dimmer and a touch blurred; every fourth flake is a little six-arm crystal instead of a dot.
 * The system's «reduce motion» leaves the sky empty (globals.css). */

const FLAKES = 28;

export function Snow() {
  const flakes = useMemo(() => Array.from({ length: FLAKES }, (_, i) => {
    const part = (n: number) => n - Math.floor(n);
    const a = part(Math.sin(i * 12.9898 + 4.1) * 43758.5453);
    const b = part(Math.sin(i * 78.233 + 1.7) * 12543.123);
    const c = part(Math.sin(i * 3.717 + 9.3) * 23421.631);
    const crystal = i % 4 === 0;
    return {
      left: a * 100,                          // % of the width
      crystal,
      size: crystal ? 7 + Math.round(b * 4)   // crystals 7–11 px
                    : 2 + Math.round(b * 4),  // dots 2–6 px
      delay: -c * 22,                         // the sky is already snowing at the first frame
      duration: 13 + b * 13,                  // 13–26 s to cross the screen — a calm fall
      sway: 3 + c * 2.5,                      // one sway, seconds
      opacity: 0.3 + c * 0.55,
      blur: !crystal && b < 0.35,             // the far depth is a touch out of focus
    };
  }), []);
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 z-30 overflow-hidden">
      {flakes.map((f, i) => (
        <span key={i} className="snow-fall absolute top-0"
              style={{ left: `${f.left}%`, animationDelay: `${f.delay}s`, animationDuration: `${f.duration}s`, opacity: f.opacity }}>
          {f.crystal ? (
            <svg className="snow-sway block text-sky-400/70 dark:text-white/70" width={f.size} height={f.size}
                 viewBox="0 0 12 12" style={{ animationDuration: `${f.sway}s` }}>
              <g fill="none" stroke="currentColor" strokeWidth="1" strokeLinecap="round">
                <path d="M6 1v10M1.7 3.5l8.6 5M10.3 3.5l-8.6 5" />
                <path d="M6 2.8L4.7 1.6M6 2.8l1.3-1.2M6 9.2l-1.3 1.2M6 9.2l1.3 1.2" />
              </g>
            </svg>
          ) : (
            <span className="snow-sway block rounded-full bg-sky-300/80 dark:bg-white/80"
                  style={{ width: f.size, height: f.size, animationDuration: `${f.sway}s`,
                           filter: f.blur ? "blur(0.6px)" : undefined }} />
          )}
        </span>
      ))}
    </div>
  );
}