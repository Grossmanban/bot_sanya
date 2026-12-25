"use client";

import { useState } from "react";
import { fund } from "@/lib/fund-api";
import { useLoad } from "@/lib/hooks";
import { Skeleton } from "@/components/ui/skeleton";
import { FundSettings } from "./fund-settings";

/** 25.12 (ТЗ «Меньше кнопок», решение владельца 3): the fund's settings live in the common «Настройки», in the
 * group «Финансовая система» — the screen itself is the same (`fund-settings.tsx`). It loads the summary itself:
 * the settings switch the system and the modules on and off, so they need its current state. */
export function FundSettingsBlock({ onChanged }: { onChanged?: () => void }) {
  const [v, setV] = useState(0);
  const summary = useLoad(() => fund.summary(), [v]);
  const s = summary.data;
  const changed = async () => {
    setV((x) => x + 1);
    onChanged?.();
  };
  return s ? <FundSettings summary={s} onChanged={changed} /> : <Skeleton className="h-64 rounded-3xl" />;
}
