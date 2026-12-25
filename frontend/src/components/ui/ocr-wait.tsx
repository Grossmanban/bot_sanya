import { LoaderCircle } from "lucide-react";

import { cn } from "@/lib/utils";

/** 25.12 (ТЗ «Пешеходы» №15): общая индикация «проверка/распознавание» — одна на мастер выплат и аналитику
 * (LADDER): затемнение, секунды ожидания и сколько распознаваний останется до перерыва после этого фото. */
export function OcrWait({ waited, label, afterLine, afterWarn, note }: {
  waited: number;
  /** «Распознаю фото…» / «Распознаю скриншоты…» */
  label: string;
  /** сколько распознаваний останется до перерыва после этого (null/undefined — не показывать) */
  afterLine?: string | null;
  /** остались последние распознавания — жёлтым */
  afterWarn?: boolean;
  /** запасной текст вместо счёта секунд (например, число скриншотов) */
  note?: string | null;
}) {
  return (
    <div className="fixed inset-0 z-[80] flex items-center justify-center bg-black/70 p-6" role="alert" aria-live="polite">
      <div className="w-full max-w-xs rounded-3xl bg-card p-6 text-center shadow-lift">
        <LoaderCircle className="mx-auto size-10 animate-spin text-primary" />
        <p className="mt-4 font-display text-lg font-semibold">{label}</p>
        <p className="mt-2 text-sm text-muted-foreground">
          {note ?? `Подождите${waited ? ` — ${waited} с` : ""}.`} Обычно 10–30 секунд, на трудном фото — до двух минут.
          Не закрывайте приложение.
        </p>
        {afterLine ? <p className={cn("mt-3 text-sm font-semibold", afterWarn && "text-wait")}>{afterLine}</p> : null}
      </div>
    </div>
  );
}
