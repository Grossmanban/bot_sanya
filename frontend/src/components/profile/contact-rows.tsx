"use client";

import { Plus, X } from "lucide-react";
import { formatPhoneInput, phoneDigits } from "@/lib/phone";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";

/** 10.12: how many numbers one person may have — the main one and four spare */
export const CONTACTS_MAX = 5;

export type ContactRow = { phone: string; label: string };

const field = "h-12 w-full rounded-2xl border-0 bg-muted px-4 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";

/** The rows of the editor from the saved numbers (an empty row when there are none). */
export function toRows(items: { phone: string; label?: string | null }[]): ContactRow[] {
  return items.length
    ? items.map((c) => ({ phone: formatPhoneInput(c.phone), label: c.label ?? "" }))
    : [{ phone: "", label: "" }];
}

/** What stops sending: nothing typed, a number that is not complete, a repeat — or null when all is right. */
export function rowsProblem(rows: ContactRow[]): string | null {
  const digits = rows.map((r) => phoneDigits(r.phone)).filter((d) => d.length > 0);
  if (!digits.length) return "Укажите хотя бы один номер";
  if (digits.some((d) => d.length < 10)) return "Какой-то из номеров указан не полностью";
  if (new Set(digits).size !== digits.length) return "Один номер указан дважды";
  return null;
}

/** What goes to the server: only the typed rows, without empty labels. */
export function rowsBody(rows: ContactRow[]): { phone: string; label: string | null }[] {
  return rows.filter((r) => phoneDigits(r.phone).length > 0).map((r) => ({ phone: r.phone, label: r.label.trim() || null }));
}

/** Whether the editor differs from the saved numbers (the numbers are compared by their digits). */
export function rowsChanged(rows: ContactRow[], saved: { phone: string; label?: string | null }[]): boolean {
  const norm = (items: { phone: string; label?: string | null }[]) =>
    JSON.stringify(items.map((c) => [phoneDigits(c.phone), (c.label ?? "").trim()]));
  return norm(rowsBody(rows)) !== norm(saved);
}

/** The number editor shared by the employee's «Контакты для связи» and the manager's card: the first row is the
 * main number (rung first), the rest are spare ones with an optional note. */
export function ContactRows({ rows, onChange, disabled }: { rows: ContactRow[]; onChange: (rows: ContactRow[]) => void; disabled?: boolean }) {
  const setRow = (i: number, patch: Partial<ContactRow>) => onChange(rows.map((r, n) => (n === i ? { ...r, ...patch } : r)));
  return (
    <div className="space-y-3">
      {rows.map((r, i) => (
        <div key={i} className="space-y-1.5">
          <span className="text-sm text-muted-foreground">
            {i === 0 ? "Основной номер — по нему звонят первым" : "Запасной номер"}
          </span>
          <div className="flex items-center gap-2">
            <input inputMode="tel" autoComplete="tel" disabled={disabled} className={cn(field, "tabular")} value={r.phone}
                   placeholder="+7 900 123-45-67" onChange={(e) => setRow(i, { phone: formatPhoneInput(e.target.value) })} />
            {rows.length > 1 && (
              <button type="button" disabled={disabled} aria-label="Убрать номер"
                      onClick={() => { tapHaptic(); onChange(rows.filter((_, n) => n !== i)); }}
                      className="press grid size-12 shrink-0 place-items-center rounded-2xl bg-muted text-muted-foreground hover:text-cancel disabled:opacity-50">
                <X className="size-5" />
              </button>
            )}
          </div>
          {i > 0 && (
            <input disabled={disabled} className={cn(field, "h-11 text-sm")} value={r.label} maxLength={40}
                   placeholder="Что это за номер — например, «рабочий»" onChange={(e) => setRow(i, { label: e.target.value })} />
          )}
        </div>
      ))}
      {rows.length < CONTACTS_MAX && (
        <button type="button" disabled={disabled} onClick={() => { tapHaptic(); onChange([...rows, { phone: "", label: "" }]); }}
                className="press flex h-11 items-center gap-2 rounded-2xl px-3 text-[15px] font-semibold text-primary hover:bg-muted disabled:opacity-50">
          <Plus className="size-5" /> Добавить запасной номер
        </button>
      )}
    </div>
  );
}
