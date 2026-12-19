"use client";

import { useEffect, useState } from "react";
import { api, type ReportCounts } from "./api";

/** ТЗ 28.10 §14: the open-request counts, shared by the bottom tab and the admin sections. Fetched on start, every
 * 30 s, when the app comes back to the screen and right after any action — viewing never changes them. */
let counts: ReportCounts | null = null;
let active = 0;
let inflight: Promise<void> | null = null;
const listeners = new Set<(c: ReportCounts | null) => void>();
// ТЗ 29.10 §2: one timer for all subscribers (was one per subscriber), and screens re-render only when a number changed
let timer: ReturnType<typeof setInterval> | null = null;
const onVisible = () => {
  if (document.visibilityState === "visible") void refreshPending();
};

const same = (a: ReportCounts | null, b: ReportCounts) =>
  !!a && Object.keys({ ...a, ...b }).every((k) => a[k as keyof ReportCounts] === b[k as keyof ReportCounts]);

export function refreshPending(): Promise<void> {
  if (active === 0) return Promise.resolve();
  inflight ??= api.admin.reportCounts()
    .then((c) => {
      if (same(counts, c)) return;
      counts = c;
      listeners.forEach((fn) => fn(c));
    })
    .catch(() => undefined)
    .finally(() => {
      inflight = null;
    });
  return inflight;
}

export function usePending(enabled: boolean): ReportCounts | null {
  const [value, setValue] = useState<ReportCounts | null>(counts);
  useEffect(() => {
    if (!enabled) return;
    active += 1;
    listeners.add(setValue);
    setValue(counts);
    void refreshPending();
    if (!timer) {
      timer = setInterval(() => void refreshPending(), 30_000);
      document.addEventListener("visibilitychange", onVisible);
    }
    return () => {
      active -= 1;
      listeners.delete(setValue);
      if (active === 0 && timer) {
        clearInterval(timer);
        timer = null;
        document.removeEventListener("visibilitychange", onVisible);
      }
    };
  }, [enabled]);
  return enabled ? value : null;
}

/** The section badges: which counts belong to which admin section (one request — one section). */
export const SECTION_COUNTS: Record<string, (keyof ReportCounts)[]> = {
  reports: ["review", "no_show"],
  discipline: ["violations"],
  onboarding: ["onboarding_new", "internship_review", "training_requests"],
  team: ["registrations", "profile_changes", "contact_changes", "payment_changes"],
  // 19.12 (объединение E): «Факт дня» вошёл в «День» — счётчик общий
  day: ["urgent", "unmarked", "actual_missing", "actual_overdue"],
  limits: ["limit_requests"],
  ladder: ["ladder_promotions", "ladder_demotions"],
  achievements: ["achievement_claims"],
  instructors: ["instructor_requests"],
  events: ["events_pending"],
  duels: ["duels_pending"],
  networks: ["no_network"],
  // 19.12 (объединение F): «Финансы» (журнал штрафов) вошли в раздел «Финансы» (payouts) — счётчик общий
  payouts: ["fines_pending", "fines_draft"],
  // 19.12 (объединение C): «Алиса» и «Яндекс Плюс» — один раздел «Продукты», счётчик общий
  products: ["alice_moderation", "alice_failed", "plus_moderation", "plus_failed"],
};

/** 19.11: what the section tile itself counts, when it is narrower than the section's decisions. «Онбординг» —
 * only the new questionnaires («Ожидают рассмотрения»): a finished internship or a training request is decided
 * quietly and must not nag on the tile; the counts stay in «Решения» and in the section's own lists. */
const TILE_COUNTS: Partial<Record<string, (keyof ReportCounts)[]>> = { onboarding: ["onboarding_new"] };

export function sectionCount(c: ReportCounts | null, section: string): number {
  return ((TILE_COUNTS[section] ?? SECTION_COUNTS[section]) ?? []).reduce((n, k) => n + (Number(c?.[k]) || 0), 0);
}

/** §27 «Решения»: the same words as the bot's /pending (backend pending.LABELS), in the same order. */
export const PENDING_LABELS: [keyof ReportCounts, string][] = [
  ["review", "📝 Отчёты на проверке"], ["no_show", "🚫 Неявки без решения"], ["actual_missing", "📊 Дни без общего факта"],
  ["actual_overdue", "📊 Просрочено без общего факта"], ["fines_pending", "🧾 Штрафы тренеров на согласовании"],
  ["fines_draft", "💸 Штрафы без суммы"], ["violations", "⚖️ Дисциплина"], ["registrations", "👤 Заявки на доступ"],
  ["onboarding_new", "🧑‍🎓 Новые анкеты"], ["internship_review", "🎯 Стажировки на проверку"],
  ["training_requests", "⏳ Обучение: ожидает согласования"], ["profile_changes", "🪪 Изменения профилей"],
  ["contact_changes", "📞 Изменения контактов"],
  ["payment_changes", "💳 Изменения реквизитов"], ["urgent", "⚡ Срочные заявки на сегодня"],
  ["unmarked", "🗓 Не отметили день (сегодня, завтра)"], ["events_pending", "🏁 Заявки в событиях"],
  ["duels_pending", "⚔️ Заявки в дуэлях"],
  // 18.12 (аудит): «по сети» неразрывно — на 360 px предлог «по» повисал в конце первой строки плитки
  ["no_network", "🌐 Не распределены по сети"], ["limit_requests", "🔓 Лимиты: запросы на дополнительный выход"],
  ["ladder_promotions", "🪜 LADDER: повышения на подтверждение"], ["ladder_demotions", "🪜 LADDER: понижения на пересмотр"],
  ["achievement_claims", "🏅 LADDER: достижения на выдачу"],
  ["instructor_requests", "🎓 Заявки на инструкторство"],
  ["alice_moderation", "📸 «Алиса»: на модерации"], ["alice_failed", "📸 «Алиса»: не отправлено"],
  ["plus_moderation", "📸 «Яндекс Плюс»: на модерации"], ["plus_failed", "📸 «Яндекс Плюс»: не отправлено"],
];

/** Which admin section decides a given count. */
export function sectionOf(key: keyof ReportCounts): string | null {
  return Object.entries(SECTION_COUNTS).find(([, keys]) => keys.includes(key))?.[0] ?? null;
}
