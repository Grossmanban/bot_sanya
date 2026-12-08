"use client";

import { useEffect, useState } from "react";
import { bindBackButton, tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { AchievementsView } from "./achievements";
import { CareerView, LeaderboardView } from "./career";

type View = "status" | "leaderboard" | "achievements";
const SEGMENTS: [View, string][] = [["status", "Статус и LP"], ["leaderboard", "Рейтинг"], ["achievements", "Достижения"]];

/** 08.12: LADDER is its own bottom-menu tab «Карьера», not a corner of the profile. */
export function CareerScreen() {
  const [view, setView] = useState<View>("status");
  useEffect(() => bindBackButton(view !== "status", () => setView("status")), [view]);
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <div className="grid grid-cols-3 gap-1 rounded-2xl bg-muted p-1">
        {SEGMENTS.map(([v, label]) => (
          <button key={v} onClick={() => { tapHaptic(); setView(v); }}
                  className={cn("press h-10 rounded-xl text-sm font-semibold", view === v ? "bg-card shadow-lift" : "text-muted-foreground")}>
            {label}
          </button>
        ))}
      </div>
      {view === "status" && <CareerView />}
      {view === "leaderboard" && <LeaderboardView />}
      {view === "achievements" && <AchievementsView />}
    </div>
  );
}
