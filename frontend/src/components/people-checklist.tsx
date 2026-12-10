"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import type { User } from "@/lib/api";

/** Ticking people by hand (the customer: no saved groups, just checkboxes each time) — a group goal, 10.12: an
 * event for chosen people. */
export function PeopleChecklist({ people, value, onChange, label }: {
  people: User[]; value: number[]; onChange: (v: number[]) => void; label: string;
}) {
  const [q, setQ] = useState("");
  const shown = people.filter((u) => (u.name ?? "").toLowerCase().includes(q.trim().toLowerCase()));
  const all = shown.length > 0 && shown.every((u) => value.includes(u.id));
  return (
    <div className="rounded-2xl bg-muted/50 p-3">
      <div className="flex items-center gap-2">
        <input className="h-10 min-w-0 flex-1 rounded-xl border-0 bg-card px-3 text-sm outline-none focus:ring-2 focus:ring-ring/25"
               placeholder="Поиск по имени" value={q} onChange={(e) => setQ(e.target.value)} />
        <Button variant="ghost" size="sm" className="h-10 shrink-0 rounded-xl"
                onClick={() => onChange(all ? value.filter((id) => !shown.some((u) => u.id === id)) : [...new Set([...value, ...shown.map((u) => u.id)])])}>
          {all ? "Снять выбор" : "Выбрать всех"}
        </Button>
      </div>
      <ul className="mt-2 max-h-64 overflow-y-auto" aria-label={label}>
        {shown.map((u) => {
          const on = value.includes(u.id);
          return (
            <li key={u.id}>
              <label className="flex cursor-pointer items-center gap-3 rounded-xl px-2 py-2 hover:bg-card">
                <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={on}
                       onChange={() => onChange(on ? value.filter((x) => x !== u.id) : [...value, u.id])} />
                <span className="min-w-0 flex-1 truncate text-[15px]">{u.name}</span>
              </label>
            </li>
          );
        })}
      </ul>
      {shown.length === 0 && <p className="px-2 py-3 text-sm text-muted-foreground">Никого не найдено.</p>}
      <p className="mt-1 px-2 text-xs text-muted-foreground">Выбрано: {value.length}</p>
    </div>
  );
}
