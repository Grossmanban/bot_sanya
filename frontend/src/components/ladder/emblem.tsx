"use client";

import type { LadderStatus } from "@/lib/api";
import { STATUS_META } from "./shared";

// 01.12 LADDER (docs/tz-ladder.md §14): street/graffiti emblems, no classic shields.
// 08.12: every status owns a distinct silhouette so they read apart even at 40px in the ranking:
// BROKE — matte stitched square with an empty pocket, GRINDER — a solid gear, CHAMP — a silver star,
// HUSTLER — a gold badge with wings and a money bag, PRIME — a glowing gem-cut diamond.

function Badge({ status, id }: { status: LadderStatus; id: string }) {
  const m = STATUS_META[status];
  const metal = `url(#${id}-metal)`;
  switch (status) {
    case "BROKE":
      return (
        <g>
          <rect x="4" y="4" width="40" height="40" rx="12" fill={m.bg} stroke={m.fg} strokeWidth="2" />
          <rect x="8.5" y="8.5" width="31" height="31" rx="9" fill="none" stroke={m.ring} strokeWidth="1.2" strokeDasharray="3 3" opacity="0.7" />
          <g fill="none" stroke={m.ring} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
            <path d="M15 19h18l-2.6 15H17.6z" />
            <path d="M19.5 19c0-4.5 9-4.5 9 0" />
            <path d="M20.5 26l7 5.5M27.5 26l-7 5.5" />
          </g>
        </g>
      );
    case "GRINDER":
      return (
        <g>
          <g fill={metal} stroke={m.fg} strokeWidth="1.4">
            {[0, 45, 90, 135, 180, 225, 270, 315].map((a) => (
              <rect key={a} x="21" y="3.5" width="6" height="8" rx="2" transform={`rotate(${a} 24 24)`} />
            ))}
            <circle cx="24" cy="24" r="15.5" />
          </g>
          <circle cx="24" cy="24" r="8" fill={m.fg} />
          <path d="M24 19.5l3.9 2.25v4.5L24 28.5l-3.9-2.25v-4.5z" fill={m.ring} />
          <circle cx="24" cy="24" r="1.6" fill={m.fg} />
        </g>
      );
    case "CHAMP":
      return (
        <g>
          <path d="M24 4l5.6 13.3 14.4 1.2-11 9.4 3.3 14.1L24 34.5 11.7 42l3.3-14.1-11-9.4 14.4-1.2z"
                fill={metal} stroke={m.ring} strokeWidth="2.4" strokeLinejoin="round" />
          <path d="M24 13l3.1 6.8 7.4.9-5.4 5.2 1.3 7.3L24 29.7l-6.4 3.5 1.3-7.3-5.4-5.2 7.4-.9z"
                fill="none" stroke="#fff" strokeOpacity="0.35" strokeWidth="1.4" strokeLinejoin="round" />
        </g>
      );
    case "HUSTLER":
      return (
        <g>
          <g fill={m.ring} opacity="0.9">
            <path d="M8 21c-3-2.5-6-2.5-7.5 0 2 .8 3.2 2.2 3.8 4-1.8.6-3 2-3.3 3.8 2.8.4 5.4-.6 7-2.8z" />
            <path d="M40 21c3-2.5 6-2.5 7.5 0-2 .8-3.2 2.2-3.8 4 1.8.6 3 2 3.3 3.8-2.8.4-5.4-.6-7-2.8z" />
          </g>
          <rect x="8" y="6" width="32" height="36" rx="11" fill={metal} stroke={m.fg} strokeWidth="1.6" />
          <path d="M19.5 17h9l3.5 12.5a3.5 3.5 0 01-3.4 4.5h-9.2a3.5 3.5 0 01-3.4-4.5z" fill={m.fg} />
          <path d="M21 17l-1.8-4.5h9.6L27 17z" fill={m.fg} />
          <path d="M24 22v9M21.2 24.6h5.6M21.2 28h5.6" stroke={m.ring} strokeWidth="2.2" strokeLinecap="round" fill="none" />
        </g>
      );
    case "PRIME":
      return (
        <g>
          <path d="M24 3l18 10.5v21L24 45 6 34.5v-21z" fill={metal} stroke={m.ring} strokeWidth="1.8" strokeLinejoin="round" />
          <path d="M16 19h16l5 6.5L24 39 11 25.5z" fill={m.ring} fillOpacity="0.9" />
          <path d="M11 25.5h26M16 19l3.5 6.5L24 19l4.5 6.5L32 19M19.5 25.5L24 39l4.5-13.5"
                fill="none" stroke={m.fg} strokeWidth="1.6" strokeLinejoin="round" />
        </g>
      );
  }
}

const CLIP: Record<LadderStatus, React.ReactNode> = {
  BROKE: <rect x="4" y="4" width="40" height="40" rx="12" />,
  GRINDER: <circle cx="24" cy="24" r="20.5" />,
  CHAMP: <path d="M24 4l5.6 13.3 14.4 1.2-11 9.4 3.3 14.1L24 34.5 11.7 42l3.3-14.1-11-9.4 14.4-1.2z" />,
  HUSTLER: <rect x="8" y="6" width="32" height="36" rx="11" />,
  PRIME: <path d="M24 3l18 10.5v21L24 45 6 34.5v-21z" />,
};

const SHINE_DUR: Record<LadderStatus, string | null> = {
  BROKE: null, GRINDER: "3.4s", CHAMP: "3s", HUSTLER: "2.8s", PRIME: "2.2s",
};

export function StatusEmblem({ status, size = 48, animated = true }: { status: LadderStatus; size?: number; animated?: boolean }) {
  const m = STATUS_META[status];
  const id = `lad-${status}`;
  const dur = SHINE_DUR[status];
  const glow = status === "PRIME" ? `drop-shadow(0 0 7px ${m.ring})` : status === "HUSTLER" ? `drop-shadow(0 0 4px ${m.ring}88)` : undefined;
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-label={status} role="img"
         style={{ color: m.fg, filter: glow }}>
      <defs>
        <linearGradient id={`${id}-metal`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={m.ring} />
          <stop offset="0.55" stopColor={m.fg} />
          <stop offset="1" stopColor={m.ring} stopOpacity="0.85" />
        </linearGradient>
        <linearGradient id={`${id}-shine`} x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#fff" stopOpacity="0" />
          <stop offset="0.5" stopColor="#fff" stopOpacity="0.55" />
          <stop offset="1" stopColor="#fff" stopOpacity="0" />
        </linearGradient>
        <clipPath id={`${id}-clip`}>{CLIP[status]}</clipPath>
      </defs>
      <Badge status={status} id={id} />
      {status === "PRIME" && (
        <g fill="#fff">
          <circle cx="10" cy="10" r="1.5"><animate attributeName="opacity" values="0.2;1;0.2" dur="1.8s" repeatCount="indefinite" /></circle>
          <circle cx="39" cy="12" r="1.1"><animate attributeName="opacity" values="1;0.2;1" dur="2.2s" repeatCount="indefinite" /></circle>
          <circle cx="38" cy="38" r="1.3"><animate attributeName="opacity" values="0.3;1;0.3" dur="1.5s" repeatCount="indefinite" /></circle>
        </g>
      )}
      {animated && dur && (
        <g clipPath={`url(#${id}-clip)`}>
          <rect x="-20" y="0" width="14" height="48" fill={`url(#${id}-shine)`} transform="skewX(-18)">
            <animate attributeName="x" from="-20" to="60" dur={dur} repeatCount="indefinite" />
          </rect>
        </g>
      )}
    </svg>
  );
}
