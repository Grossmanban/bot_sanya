"use client";

import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { ApiError, newKey } from "./api";
import { PaneContext } from "./panes";
import { haptic } from "./telegram";

/** Load data on mount and whenever deps change; keeps previous data while reloading.
 * 10.12: a kept-alive screen (lib/panes) shown again fetches its data afresh — as a screen opened for the
 * first time does — but quietly: what is already drawn stays, no skeleton, a failed request changes nothing.
 * `sync = false` — the data feeds a draft the person is editing (the settings, a point's allowance) and a fresh
 * copy would throw the unsaved part away: such a screen keeps what it loaded. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[], sync = true) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const seq = useRef(0);
  const again = useContext(PaneContext).again;
  const shown = useRef(again);

  const reload = useCallback(async () => {
    // 09.12: only the newest request may write — a slow outdated answer must not overwrite a fresh one
    const mine = ++seq.current;
    setLoading(true);
    try {
      const loaded = await fnRef.current();
      if (mine !== seq.current) return;
      setData(loaded);
      setError(null);
    } catch (e) {
      if (mine !== seq.current) return;
      setError(e instanceof ApiError ? e : new ApiError(0, "error", String(e)));
    } finally {
      if (mine === seq.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  useEffect(() => {
    // a screen mounted inside a pane that was already shown again is loaded by the effect above, as always
    if (!sync || shown.current === again) return;
    shown.current = again;
    const mine = ++seq.current;
    fnRef.current()
      .then((loaded) => {
        if (mine !== seq.current) return;
        setData(loaded);
        setError(null);
      })
      .catch(() => undefined);
  }, [again, sync]);

  return { data, error, loading, reload, setData };
}

/**
 * Runs one user action at a time with a stable idempotency key per action name:
 * a double tap or a retry after a network error reuses the key, so the server applies it once.
 */
export function useAction() {
  const [busy, setBusy] = useState<string | null>(null);
  const keys = useRef<Record<string, string>>({});

  const run = useCallback(
    async <T,>(name: string, fn: (key: string) => Promise<T>, success?: string): Promise<T | undefined> => {
      if (busy) return undefined;
      const key = (keys.current[name] ??= newKey());
      setBusy(name);
      try {
        const result = await fn(key);
        keys.current = {};
        void import("./pending").then((m) => m.refreshPending());  // a decision changes the «ждут решения» counts
        haptic("success");
        if (success) toast.success(success);
        return result;
      } catch (e) {
        // keep the key only for network failures (request may have reached the server)
        if (!(e instanceof ApiError) || e.status !== 0) delete keys.current[name];
        haptic("error");
        // these two are questions the screen asks with its own dialog — a toast next to it would double it
        if (!(e instanceof ApiError && (e.code === "final_confirm_required" || e.code === "ocr_confirm"))) {
          toast.error(e instanceof ApiError ? e.message : "Что-то пошло не так");
        }
        throw e;
      } finally {
        setBusy(null);
      }
    },
    [busy],
  );

  return { busy, run };
}

/** Current Moscow time as HH:MM. */
export function moscowTime(): string {
  return new Intl.DateTimeFormat("ru-RU", { timeZone: "Europe/Moscow", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date());
}

export function moscowToday(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Moscow" }).format(new Date());
}

export function readLocal(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writeLocal(key: string, value: string) {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* private mode */
  }
}
