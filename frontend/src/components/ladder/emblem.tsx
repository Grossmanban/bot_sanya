"use client";

import type { LadderStatus } from "@/lib/api";
import { cn } from "@/lib/utils";
import { STATUS_META } from "./shared";

// 01.12 LADDER (docs/tz-ladder.md §14): street/graffiti emblems, no classic shields.
// 08.12: the owner's own artwork (art/ladder → frontend/public/ladder), one image per status.
// 19.12 (ТЗ улучшения §5): WebP вместо PNG — та же картинка 256×256, но ~20 КБ вместо ~80 КБ.
// The shine sweep is masked by the art itself so it never paints over the transparent background.
const SRC: Record<LadderStatus, string> = {
  BROKE: "/ladder/broke.webp",
  GRINDER: "/ladder/grinder.webp",
  CHAMP: "/ladder/champ.webp",
  HUSTLER: "/ladder/hustler.webp",
  PRIME: "/ladder/prime.webp",
};

export function StatusEmblem({ status, size = 48, animated = true }: { status: LadderStatus; size?: number; animated?: boolean }) {
  const m = STATUS_META[status];
  const src = SRC[status];
  const glow = status === "PRIME" ? `drop-shadow(0 0 ${Math.max(4, size / 8)}px ${m.ring})`
    : status === "HUSTLER" ? `drop-shadow(0 0 ${Math.max(3, size / 12)}px ${m.ring}88)` : undefined;
  return (
    <span className="relative inline-block shrink-0" style={{ width: size, height: size }}>
      {size >= 40 && (
        // 09.12: a soft halo of the status colour — the dark BROKE art used to vanish on the dark screen
        <span aria-hidden className="absolute inset-0 rounded-full"
              style={{ background: `radial-gradient(circle, ${m.ring}40 0%, transparent 72%)`, boxShadow: `inset 0 0 0 1px ${m.ring}4D` }} />
      )}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={src} alt={status} width={size} height={size} draggable={false}
           className="relative size-full select-none object-contain" style={{ filter: glow }} />
      {animated && (
        <span aria-hidden className={cn("ladder-shine", status === "PRIME" && "ladder-shine-fast")}
              style={{ maskImage: `url(${src})`, WebkitMaskImage: `url(${src})`, maskSize: "100% 100%", WebkitMaskSize: "100% 100%" }} />
      )}
    </span>
  );
}
