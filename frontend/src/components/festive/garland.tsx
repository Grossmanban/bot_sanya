"use client";

import { cn } from "@/lib/utils";

/** 19.12: the New Year garland under the app header while the owner's theme switch (`festive_theme`) is on.
 * A wire with twelve bulbs of four festive colours; every second bulb hangs a little lower, so the string reads
 * as a sagging one. The twinkle is pure CSS (garland-twinkle in globals.css), staggered by index — no timers.
 * The system's «reduce motion» stills the bulbs (the global rule), they stay lit. */

const COLORS = ["var(--festive-red)", "var(--festive-gold)", "var(--festive-pine)", "var(--festive-ice)"];
const BULBS = 12;

export function Garland({ className }: { className?: string }) {
  return (
    <div aria-hidden className={cn("pointer-events-none relative h-4 select-none", className)}>
      <span className="absolute inset-x-0 top-0 h-px bg-foreground/20" />
      <span className="absolute inset-x-1 top-0 flex justify-between">
        {Array.from({ length: BULBS }, (_, i) => (
          <span key={i} className="flex flex-col items-center" style={{ marginTop: i % 2 ? 3 : 0 }}>
            <span className="h-1 w-px bg-foreground/25" />
            <span className="garland-bulb size-1.5 rounded-full"
                  style={{ background: COLORS[i % COLORS.length], color: COLORS[i % COLORS.length],
                           animationDelay: `${(i % 5) * 0.45}s` }} />
          </span>
        ))}
      </span>
    </div>
  );
}