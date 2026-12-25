"use client";

import { useEffect, useState } from "react";
import { Check, LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { api, type Day, type LimitDay, type Point } from "@/lib/api";
import { WEEKDAYS, dayMonth, parseDay } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { tapHaptic, haptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { VolumeStepper } from "./volume-stepper";

const num = (n: number) => n.toLocaleString("ru-RU");

/** 01.12: «Запрос на дополнительный выход» — the individual over-limit exception, bottom-sheet style.
 *  25.12 (ТЗ «Пешеходы» №12): открыт по кнопке с любого дня, тексты нейтральные (день может быть и не
 *  полным), точка в заявке обязательна, когда включена настройка limit_request_point. */
export function RequestSheet({ day, limit, open, onClose, onDone, prefill, points = [] }: {
  day: Day;
  limit: LimitDay;
  open: boolean;
  onClose: () => void;
  onDone: () => Promise<void> | void;
  /** 25.12 хотфикс: объём, который сотрудник пытался записать (при limit_full на неполном дне) — подставляем в степпер */
  prefill?: string;
  /** 25.12 (№12): точки для обязательного выбора в заявке */
  points?: Point[];
}) {
  const [volume, setVolume] = useState("");
  const [comment, setComment] = useState("");
  const [point, setPoint] = useState("");
  const [sent, setSent] = useState(false);
  const { busy, run } = useAction();
  const { weekday } = parseDay(day.date);
  const v = Number(volume) || 0;
  const pointRequired = !!limit.point_required;

  // при открытии подставляем объём из формы (если был) — чтобы не вводить заново после «лимит заполнен»
  useEffect(() => {
    if (open) setVolume(prefill ?? "");
  }, [open, prefill]);

  const submit = async () => {
    try {
      const res = await run("request", (k) =>
        api.limitRequest(day.date, v, comment.trim() || null, k, pointRequired ? point.trim() : null));
      if (res) {
        haptic("success");
        setSent(true);
      }
    } catch {
      /* toast shown */
    }
  };

  const close = () => {
    onClose();
    setSent(false);
    setVolume("");
    setComment("");
    setPoint("");
  };

  return (
    <Drawer open={open} onOpenChange={(o) => !o && close()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">Запрос на дополнительный выход</DrawerTitle>
        <DrawerDescription className="sr-only">Индивидуальное разрешение выйти сверх лимита команды</DrawerDescription>
        <div className="pb-safe overflow-y-auto px-5 pt-2">
          {sent ? (
            <div className="space-y-5 py-6 text-center">
              <span className="pop mx-auto grid size-16 place-items-center rounded-full bg-go-soft">
                <Check className="size-8 text-go" strokeWidth={3} />
              </span>
              <div>
                <h2 className="font-display text-xl font-semibold">Запрос отправлен!</h2>
                <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
                  Ваш запрос на дополнительный выход отправлен администрации. Ожидайте решения.
                </p>
              </div>
              <Button size="lg" className="press h-12 w-full rounded-2xl font-semibold"
                      onClick={async () => { await onDone(); close(); }}>
                Понятно
              </Button>
            </div>
          ) : (
            <div className="space-y-5 py-2">
              <div>
                <h2 className="font-display text-xl font-semibold">Запрос на дополнительный выход</h2>
                <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">
                  Запросите у администрации индивидуальное разрешение выйти сверх установленного
                  лимита команды на эту дату — рассмотрим и сообщим решение.
                </p>
              </div>

              <dl className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-2xl bg-muted/60 p-4 text-[15px]">
                <div>
                  <dt className="text-xs text-muted-foreground">Дата</dt>
                  <dd className="mt-0.5 font-semibold">{WEEKDAYS[weekday]}, {dayMonth(day.date)}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Лимит команды на день</dt>
                  <dd className="mt-0.5 font-semibold tabular">{limit.limit != null ? `${num(limit.limit)} шт.` : "скрыт"}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Уже запрошено</dt>
                  <dd className="mt-0.5 font-semibold tabular">{limit.reserved != null ? `${num(limit.reserved)} шт.` : "скрыто"}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted-foreground">Фактически выполнено</dt>
                  <dd className="mt-0.5 font-semibold tabular">{limit.done != null ? `${num(limit.done)} шт.` : "скрыто"}</dd>
                </div>
              </dl>
              <p className="rounded-2xl bg-wait-soft px-4 py-3 text-sm text-wait">
                Выход сверх лимита возможен только по индивидуальному разрешению администрации.
              </p>

              <div className="space-y-1.5">
                <span className="text-sm text-muted-foreground">Желаемый объём, шт.</span>
                <VolumeStepper value={volume} onChange={setVolume} />
              </div>

              {pointRequired && (
                <div className="space-y-1.5">
                  <span className="text-sm text-muted-foreground">Точка</span>
                  {points.length > 0 ? (
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                      {points.map((p) => (
                        <button key={p.id} type="button"
                                onClick={() => { tapHaptic(); setPoint(p.name); }}
                                className={cn("press truncate rounded-2xl px-3.5 py-2.5 text-left text-[15px] font-semibold",
                                  point.toLocaleLowerCase("ru") === p.name.toLocaleLowerCase("ru")
                                    ? "bg-primary text-primary-foreground" : "bg-muted")}>
                          {p.name}
                        </button>
                      ))}
                    </div>
                  ) : (
                    <input className="h-13 w-full rounded-2xl border-0 bg-muted px-4 text-base outline-none transition-shadow focus:ring-2 focus:ring-ring/25"
                           placeholder="Например, Европа" maxLength={100} value={point}
                           onChange={(e) => setPoint(e.target.value)} />
                  )}
                  <p className="text-xs text-muted-foreground">Укажите точку, на которой планируете работать.</p>
                </div>
              )}

              <label className="block space-y-1.5">
                <span className="text-sm text-muted-foreground">Комментарий для администратора (необязательно)</span>
                <textarea rows={3} value={comment} onChange={(e) => setComment(e.target.value.slice(0, 500))}
                          placeholder="Почему хотите выйти сверх лимита"
                          className="w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
              </label>

              <div className="flex gap-2">
                <Button variant="ghost" className="h-12 rounded-2xl" onClick={close}>Отмена</Button>
                <Button size="lg" className="press h-12 flex-1 rounded-2xl font-semibold"
                        disabled={!!busy || v <= 0 || (pointRequired && !point.trim())} onClick={submit}>
                  {busy === "request" && <LoaderCircle className="animate-spin" />} Отправить запрос
                </Button>
              </div>
            </div>
          )}
        </div>
      </DrawerContent>
    </Drawer>
  );
}
