"use client";

import { cn } from "@/lib/utils";

/** 19.12 (премиальная редакция): the New Year garland under the app header while the owner's theme switch is on.
 * A sagging wire (one quadratic curve, stretched to the width, stroke kept hairline) with eleven glass bulbs:
 * a cap, a teardrop glass of the festive colour, a white specular dot and a faint halo — miniature lights, not
 * glowing dots. Each bulb hangs at the wire's own height at its place, so the string reads as one curve.
 * The twinkle is a slow soft opacity swing (garland-twinkle in globals.css), staggered by index — no timers.
 * The system's «reduce motion» stills the bulbs (the global rule), they stay lit. */

const COLORS = ["var(--festive-gold)", "var(--festive-red)", "var(--festive-pine)", "var(--festive-ice)"];
const BULBS = 11;
/** the wire: M0 2 Q 200 16 400 2 — its height at t is 2 + 28·t·(1−t) */
const wireY = (t: number) => 2 + 28 * t * (1 - t);

export function Garland({ className }: { className?: string }) {
  return (
    <div aria-hidden className={cn("pointer-events-none relative h-[26px] select-none", className)}>
      <svg className="absolute inset-0 h-full w-full text-foreground" viewBox="0 0 400 26" preserveAspectRatio="none">
        <path d="M0 2 Q 200 16 400 2" fill="none" stroke="currentColor" strokeOpacity="0.22" strokeWidth="1"
              vectorEffect="non-scaling-stroke" />
      </svg>
      {Array.from({ length: BULBS }, (_, i) => {
        const t = i / (BULBS - 1);
        return (
          <span key={i} className="absolute" style={{ left: `${t * 100}%`, top: wireY(t), transform: "translateX(-50%)" }}>
            <svg width="12" height="15" viewBox="0 0 12 15" className="garland-bulb block"
                 style={{ color: COLORS[i % COLORS.length], animationDelay: `${(i % 5) * 0.6}s` }}>
              <circle cx="6" cy="8.6" r="5.4" fill="currentColor" opacity="0.16" />
              <rect x="4.9" y="0" width="2.2" height="2.6" rx="0.6" fill="currentColor" opacity="0.55" />
              <path d="M6 2.4 C 8.6 2.4 9.6 5 9.6 7.2 C 9.6 9.8 8 11.6 6 11.6 C 4 11.6 2.4 9.8 2.4 7.2 C 2.4 5 3.4 2.4 6 2.4 Z"
                    fill="currentColor" />
              <circle cx="4.7" cy="5.6" r="1" fill="#fff" opacity="0.65" />
            </svg>
          </span>
        );
      })}
    </div>
  );
}