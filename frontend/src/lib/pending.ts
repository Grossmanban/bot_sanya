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



