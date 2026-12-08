"use client";

import type { LadderStatus } from "@/lib/api";
import { STATUS_META } from "./shared";

// 01.12 LADDER (docs/tz-ladder.md §14): street/graffiti emblems, one style, no classic shields.
// BROKE — empty pockets, GRINDER — the grinding gear, CHAMP — star, HUSTLER — winged money bag, PRIME — diamond.
const SYMBOL: Record<LadderStatus, React.ReactNode> = {
  BROKE: (
    <g fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M14 18h20l-3 16H17z" />
      <path d="M19 18c0-4 10-4 10 0" />
      <path d="M20 26l8 6M28 26l-8 6" />
    </g>
  ),
  GRINDER: (
    <g fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="24" cy="24" r="6" />
      <path d="M24 12v4M24 32v4M12 24h4M32 24h4M15.5 15.5l3 3M29.5 29.5l3 3M32.5 15.5l-3 3M18.5 29.5l-3 3" />
    </g>
  ),
  CHAMP: (
    <path fill="currentColor" d="M24 11l4.2 8.6 9.5 1.3-6.9 6.6 1.7 9.4L24 32.4l-8.5 4.5 1.7-9.4-6.9-6.6 9.5-1.3z" />
  ),
  HUSTLER: (
    <g fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M19 18h10l4 14a3 3 0 01-3 4H18a3 3 0 01-3-4z" />
      <path d="M21 18l-2-5h10l-2 5" />
      <path d="M24 24v8M21.5 26.5h5M21.5 29.5h5" />
      <path d="M15 22c-4-1-6 1-7 4 3 1 6 0 7-2M33 22c4-1 6 1 7 4-3 1-6 0-7-2" />
    </g>
  ),
  PRIME: (
    <g fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
      <path d="M16 18h16l6 7-14 15L10 25z" />
      <path d="M10 25h28M16 18l4 7 4-7 4 7 4-7M20 25l4 15 4-15" />
    </g>
  ),
};

export function StatusEmblem({ status, size = 48, animated = true }: { status: LadderStatus; size?: number; animated?: boolean }) {
  const m = STATUS_META[status];
  const id = `lad-${status}`;
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-label={status} role="img"
         style={{ color: m.fg, filter: status === "PRIME" ? `drop-shadow(0 0 6px ${m.ring})` : undefined }}>
      <defs>
        <linearGradient id={`${id}-bg`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={m.ring} stopOpacity="0.28" />
          <stop offset="1" stopColor={m.fg} stopOpacity="0.1" />
        </linearGradient>
        <linearGradient id={`${id}-shine`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#fff" stopOpacity="0" />
          <stop offset="0.5" stopColor="#fff" stopOpacity="0.55" />
          <stop offset="1" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
        <clipPath id={`${id}-clip`}><rect x="3" y="3" width="42" height="42" rx="13" /></clipPath>
      </defs>
      <rect x="3" y="3" width="42" height="42" rx="13" fill={`url(#${id}-bg)`} stroke={m.ring} strokeWidth="1.6" />
      {SYMBOL[status]}
      {status === "PRIME" && (
        <g fill={m.ring}>
          <circle cx="9" cy="9" r="1.4" /><circle cx="40" cy="12" r="1.1" /><circle cx="38" cy="39" r="1.3" />
        </g>
      )}
      {animated && (
        <g clipPath={`url(#${id}-clip)`}>
          <rect x="-20" y="0" width="14" height="48" fill={`url(#${id}-shine)`} transform="skewX(-18)">
            <animate attributeName="x" from="-20" to="60" dur={status === "PRIME" ? "2.2s" : "3.4s"} repeatCount="indefinite" />
          </rect>
        </g>
      )}
    </svg>
  );
}
