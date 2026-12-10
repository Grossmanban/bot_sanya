"use client";

import { Copy, Phone } from "lucide-react";
import { toast } from "sonner";
import { callFallback, isIosTelegram, openCallPage, tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";

/** 10.12: a phone number that is called by a tap («Обзвон», the contacts of «Команда», a contacts request).
 * The main number of a person is solid, the spare ones are quiet; the copy icon is the way out when the
 * client does not open tel: links. The number is a real tel: anchor — iOS shows its own call dialog and
 * Android opens the dialer; WebApp.openLink and JS navigation do nothing for tel: inside Telegram. */
export function PhonePill({ pretty, tel, label, name, solid, onCall, className, copy = true }: {
  pretty: string;
  tel: string;
  label?: string | null;
  /** чьё имя показать на странице звонка (iOS) */
  name?: string | null;
  /** the main number — the solid button */
  solid?: boolean;
  /** runs before the dialer opens (the call list writes down the attempt) */
  onCall?: () => void;
  className?: string;
  copy?: boolean;
}) {
  return (
    <span className={cn("inline-flex max-w-full items-center rounded-full", solid ? "bg-primary text-primary-foreground" : "bg-muted", className)}>
      <a href={tel} onClick={(e) => {
        onCall?.(); tapHaptic();
        if (isIosTelegram()) { e.preventDefault(); openCallPage(tel, name ?? undefined); } else callFallback(tel, name ?? undefined);
      }}
         aria-label={`Позвонить: ${label ? `${label}, ` : ""}${pretty}`}
         className="press inline-flex h-11 min-w-0 items-center gap-2 rounded-full pl-4 text-[15px] font-semibold tabular"
         style={solid ? { paddingRight: copy ? 6 : 16 } : undefined}>
        <Phone className="size-4 shrink-0" strokeWidth={2.2} />
        <span className="truncate">{pretty}</span>
        {label && <span className={cn("hidden truncate text-xs font-normal sm:inline", solid ? "text-primary-foreground/70" : "text-muted-foreground")}>
          {label}
        </span>}
      </a>
      {copy && (
        <button type="button" aria-label="Скопировать номер" onClick={() => { tapHaptic(); void copyPhone(pretty); }}
                className="press grid size-10 shrink-0 place-items-center rounded-full hover:bg-black/10 dark:hover:bg-white/10">
          <Copy className="size-3.5 opacity-70" />
        </button>
      )}
    </span>
  );
}

export async function copyPhone(pretty: string) {
  try {
    await navigator.clipboard.writeText(pretty);
    toast.success("Номер скопирован");
  } catch {
    toast.error("Не удалось скопировать — выделите номер вручную");
  }
}
