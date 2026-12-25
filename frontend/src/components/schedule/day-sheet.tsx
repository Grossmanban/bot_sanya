"use client";

import { useEffect, useMemo, useState } from "react";
import { Clock3, Coins, LoaderCircle, MapPin } from "lucide-react";
import { toast } from "sonner";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { api, ApiError, isStaff, type Day, type LastShift, type LimitDay, type Point, type Pricing, type Shift, type User } from "@/lib/api";
import { STATUS_META, WEEKDAYS, bonusText, dayMonth, dayState, parseDay, plural, rub, timeRange, weekdaysText } from "@/lib/format";
import { readLocal, useAction, writeLocal } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { DayLanes, type Lane } from "../day-line";
import { initialForm, prefillFrom, ShiftForm, validateForm, type FormState } from "./shift-form";
import { DayVolumeCard, summaryOfDay } from "./limits-hero";
import { RequestSheet } from "./request-sheet";
import { ReportBlock } from "../report/report-block";

type Mode = "view" | "create" | "edit" | "restore" | "contact";

export interface DetailProps {
  user: User;
  pricing: Pricing;
  locations: string[];
  points: Point[];
  onChanged: () => Promise<void> | void;
  onOpenProfile: () => void;
  /** 01.12: the team-limit picture of this day (null when the system is off) */
  limit?: LimitDay | null;
  /** 10.12: the person's latest shift — a new booking starts from it («как в прошлый раз») */
  lastShift?: LastShift | null;
}

/** «22:00» out of the deadline's ISO. */
function deadlineTime(iso: string | undefined) {
  return iso ? iso.slice(11, 16) : "22:00";
}

/** How long until a moment, ticking every 30 s: «3 ч 12 мин», «12 мин». */
function useLeft(iso: string | undefined) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  if (!iso) return null;
  const left = Date.parse(iso) - now;
  if (left <= 0) return null;
  const h = Math.floor(left / 3_600_000);
  const m = Math.max(1, Math.floor((left % 3_600_000) / 60_000));
  const d = Math.floor(h / 24);
  return d > 0 ? `${d} д ${h % 24} ч` : h > 0 ? `${h} ч ${m} мин` : `${m} мин`;
}

/** ТЗ 27.10 §16: what can still be changed and the timer to the next limit. */
function DeadlineNote({ day, shift }: { day: Day; shift: Shift | null }) {
  const midnight = `${day.date}T00:00:00+03:00`;
  const toDeadline = useLeft(day.deadline);  // the server sends it with the Moscow offset
  const toMidnight = useLeft(midnight);
  if (day.is_past || !shift || !["active", "restored", "cancelled", "pre_declared_off"].includes(shift.status)) return null;
  if (shift.report_state) return null;
  if (day.phase === "open" && toDeadline) {
    return (
      <p className="flex items-center gap-2 rounded-2xl bg-muted/60 px-4 py-3 text-sm">
        <Clock3 className="size-4 shrink-0 text-muted-foreground" />
        <span>Менять всё и брать выходной можно до {deadlineTime(day.deadline)} накануне — осталось <b className="tabular">{toDeadline}</b>.</span>
      </p>
    );
  }
  if (day.phase === "late" && toMidnight) {
    return (
      <p className="flex items-center gap-2 rounded-2xl bg-wait-soft px-4 py-3 text-sm">
        <Clock3 className="size-4 shrink-0 text-wait" />
        <span>Объём и статус зафиксированы. Время и точку можно менять до 00:00 — осталось <b className="tabular">{toMidnight}</b>.</span>
      </p>
    );
  }
  if (day.phase === "started") {
    return <p className="rounded-2xl bg-muted/60 px-4 py-3 text-sm text-muted-foreground">День смены наступил — изменить смену можно только через администратора.</p>;
  }
  return null;
}

/** Phones and iPad portrait: the day opens in a bottom sheet. */
export function DaySheet({ day, onClose, ...props }: DetailProps & { day: Day | null; onClose: () => void }) {
  return (
    <Drawer open={!!day} onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[1.75rem] border-0 bg-card">
        {day && (
          <>
            <DrawerTitle className="sr-only">{WEEKDAYS[parseDay(day.date).weekday]}</DrawerTitle>
            <DrawerDescription className="sr-only">{dayMonth(day.date)}</DrawerDescription>
            <div className="pb-safe overflow-y-auto px-5 pt-2">
              <DayDetail day={day} {...props} />
            </div>
          </>
        )}
      </DrawerContent>
    </Drawer>
  );
}

/** Everything about one day: who works when, my shift and its actions. */
export function DayDetail({ day, user, pricing, locations, points, onChanged, onOpenProfile, limit, lastShift }: DetailProps & { day: Day }) {
  const shift = day.my_shift;
  const [mode, setMode] = useState<Mode>(shift ? "view" : "create");
  // 10.12 (этап 6 дорожной карты): «как в прошлый раз» — a new booking starts from the person's latest shift:
  // time, point and volume are already filled in. A point that is full on this day isn't suggested
  const template = useMemo(() => {
    const last = lastShift ?? null;
    if (!last) return null;
    // the point is the manager's to assign — the old one isn't shown as «assigned»
    if (pricing.point_locked || !last.location) return { ...last, location: null };
    const point = points.find((p) => p.name.toLocaleLowerCase("ru") === last.location!.toLocaleLowerCase("ru"));
    // 11.12: the limit in force on this day — the weekday's own, else the point's general one
    const limit = (point && day.points_limit?.[point.name]) || point?.capacity;
    const full = !!point && !!limit && (day.points_load?.[point.name] ?? 0) >= limit;
    // a point that has been closed since isn't among the offered ones — the person picks another
    const gone = points.length > 0 && !point;
    return full || gone ? { ...last, location: null } : last;
  }, [lastShift, day, points, pricing.point_locked]);
  const [form, setForm] = useState<FormState>(() => initialForm(template, readLocal("last-location") ?? undefined));
  const [confirm, setConfirm] = useState<null | "cancel">(null);
  const [message, setMessage] = useState("");
  const [requesting, setRequesting] = useState(false);
  const { busy, run } = useAction();
  // 01.12: the day is full and the person has no booking — the exception flow replaces the form
  const req = limit?.my_request ?? null;
  const gate = !!limit && !shift && (limit.state === "full" || limit.state === "requested" || limit.state === "rejected");

  // reset when the shift changes state underneath (after an action or a poll)
  const stateKey = `${day.date}:${shift?.id ?? "none"}:${shift?.status ?? "none"}`;
  useEffect(() => {
    setMode(shift ? "view" : "create");
    setForm(initialForm(template, readLocal("last-location") ?? undefined));
    setConfirm(null);
  }, [stateKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const working = user.work_status === "working";
  const state = dayState(shift);
  const meta = STATUS_META[state];
  // after 22:00 the day before there's no booking for tomorrow (from 00:00 — an urgent one for today)
  const closed = !shift && day.phase === "late";
  const formMode = mode !== "view" && mode !== "contact" && !(mode === "create" && closed);
  // ТЗ 28.10 §9: «Не работаю» closes new shifts and editing; cancelling a booked shift stays possible
  const blocked = !working;
  // 22:00 the day before has passed: the volume stays, only the time and the point change
  const volumeLocked = mode === "edit" && !!shift && !shift.volume_open;

  const { weekday } = parseDay(day.date);

  // 19.11: «Запретить самостоятельно выбирать точку» — the form has no picker and books the day without a point
  const pointLocked = !!pricing.point_locked;

  async function submit() {
    const payload = validateForm(form, pointLocked);
    if (typeof payload === "string") {
      toast.error(payload);
      return;
    }
    writeLocal("last-location", payload.location ?? "");
    try {
      if (mode === "create") {
        const res = await run("create", (k) => api.create(day.date, payload, k));
        if (res?.shift?.status === "awaiting_approval") toast("Заявка на сегодня у администратора");
        else toast.success("Ты в графике");
      } else if (mode === "edit" && shift) {
        if (await run("edit", (k) => api.edit(shift.id, payload, k), "Смена изменена")) setMode("view");

      } else if (mode === "restore" && shift) {
        await run("restore", (k) => api.restore(shift.id, payload, k), "Смена восстановлена");
      }
      await onChanged();
    } catch (e) {
      // 25.12 хотфикс: 409 limit_full приходит и на НЕполном дне, когда объём записи превышает остаток.
      // Кнопка «Запросить разрешение» раньше была только при state==="full", и сотрудник оставался без действия
      // («жму Выйду — ничего не происходит»). Открываем запрос индивидуального разрешения с его объёмом.
      if (e instanceof ApiError && e.code === "limit_full") {
        setRequesting(true);
      }
    }
  }

  async function act(name: string, fn: (key: string) => Promise<unknown>, success: string) {
    try {
      await run(name, fn, success);
      await onChanged();
    } catch {
      /* toast shown */
    }
  }

  // the day at a glance: me first, then colleagues
  const lanes: Lane[] = [];
  if (formMode) {
    lanes.push({ key: "me", name: "Ты", start_time: form.start_time, end_time: form.end_time, state: "none", highlight: true });
  } else if (shift) {
    lanes.push({ key: "me", name: "Ты", start_time: shift.start_time, end_time: shift.end_time, state, highlight: true });
  }
  day.colleagues.forEach((c, i) =>
    lanes.push({ key: `c${i}`, name: c.name, start_time: c.start_time, end_time: c.end_time, state: "active", caption: c.location ?? undefined }),
  );
  // 19.12 (просьба владельца): при скрытии имён коллеги «на выходных» не плодят список — одна строка «Коллеги на
  // выходных — N человек» ниже; когда имена видны, показываем каждого отдельно, как раньше.
  if (!day.names_hidden) {
    day.colleagues_off.forEach((c, i) => lanes.push({ key: `o${i}`, name: c.name, start_time: null, end_time: null, state: "pre_declared_off" }));
  }
  const offCount = day.names_hidden ? day.colleagues_off.length : 0;

  const submitLabel = () => {
    const range = form.start_time && form.end_time ? ` ${form.start_time}–${form.end_time}` : "";
    if (mode === "edit") return "Сохранить изменения";
    if (mode === "restore") return `Вернуться в график${range}`;
    return day.is_today ? `Попроситься на сегодня${range}` : `Выйду${range}`;
  };

  return (
    <div className="space-y-6">
      <header className="flex items-start justify-between gap-3">
        <div>
          <h2 className="font-display text-2xl font-semibold">{WEEKDAYS[weekday]}</h2>
          <p className="mt-0.5 text-muted-foreground">
            {dayMonth(day.date)}
            {day.is_today ? ", сегодня" : ""}
          </p>
        </div>
        {shift && (
          <span key={state} className={cn("pop mt-1 flex items-center gap-1.5 rounded-full px-3 py-1 text-sm font-semibold", meta.soft, meta.text)}>
            <span className={cn("size-1.5 rounded-full", meta.dot)} />
            {meta.label}
          </span>
        )}
      </header>

      {(lanes.length > 0 || offCount > 0) && (
        <div className="rounded-2xl bg-muted/60 p-3.5">
          {lanes.length > 0 && <DayLanes lanes={lanes} />}
          {offCount > 0 && (
            <p className={cn("text-sm text-muted-foreground", lanes.length > 0 && "mt-2.5")}>
              Коллеги на выходных — <b className="tabular text-foreground">{offCount}</b> {plural(offCount, "человек", "человека", "человек")}
            </p>
          )}
        </div>
      )}

      {/* 19.12 (ТЗ индикации): карточка объёма дня — ВСЕГДА, в том числе когда зритель сам записан на день
          и когда день заполнен; сотруднику с выключенными цифрами — компактный статус ниже (gate) */}
      {limit && (isStaff(user) || limit.reserved != null || limit.done != null || limit.limit != null) && (
        <DayVolumeCard v={summaryOfDay(limit)} dateIso={day.date} compact
                       mode={day.is_past ? "past" : day.is_today ? "today" : "future"} />
      )}
      {limit?.state === "allowed" && !shift && (
        <Notice tone="go">
          <b>Разрешено выйти.</b> Администратор одобрил ваш запрос — запишитесь на этот день сверх лимита.
          Разрешение одноразовое и действует до конца даты.
        </Notice>
      )}

      {gate && limit && (
        <div className="row-in space-y-3">
          {limit.state === "full" && (
            <>
              <Notice tone="muted">
                Лимит на этот день заполнен. Вся доступная нагрузка команды на этот день уже распределена.
                Если вы всё равно хотите выйти, можете запросить индивидуальное разрешение у администратора.
              </Notice>
              <Button size="lg" className="press h-14 w-full rounded-2xl text-base font-semibold"
                      onClick={() => setRequesting(true)}>
                Запросить разрешение
              </Button>
            </>
          )}
          {limit.state === "requested" && req && (
            <>
              <Notice tone="wait">
                <span className="flex items-center gap-1.5 font-semibold"><Clock3 className="size-4" /> Запрос отправлен</span>
                <span className="mt-1 block">Объём: {req.volume} шт. Ожидайте решения администратора.</span>
                {req.comment && <span className="mt-1 block text-muted-foreground">Комментарий: {req.comment}</span>}
              </Notice>
              <Button size="lg" variant="secondary" className="press h-12 w-full rounded-2xl text-[15px] font-semibold"
                      disabled={!!busy}
                      onClick={() => act("limit-cancel", (k) => api.limitCancel(req.id, k), "Запрос отменён")}>
                {busy === "limit-cancel" && <LoaderCircle className="animate-spin" />} Отменить запрос
              </Button>
            </>
          )}
          {limit.state === "rejected" && (
            <>
              <Notice tone="cancel">
                Запрос отклонён{req?.decision_reason ? `: ${req.decision_reason}` : "."} Можно отправить новый запрос.
              </Notice>
              <Button size="lg" className="press h-14 w-full rounded-2xl text-base font-semibold"
                      onClick={() => setRequesting(true)}>
                Запросить снова
              </Button>
            </>
          )}
          <Button size="lg" variant="secondary" className="press h-12 w-full rounded-2xl text-[15px] font-semibold"
                  disabled={!!busy || !working}
                  onClick={() => act("off", (k) => api.preDeclareOff(day.date, k), "Отмечен выходной")}>
            {busy === "off" && <LoaderCircle className="animate-spin" />} Отметить выходной
          </Button>
        </div>
      )}

      {formMode && !gate ? (
        <div className="space-y-4">
          {mode === "edit" && shift && !shift.volume_open && (
            <Notice tone="muted">После {deadlineTime(shift.deadline)} накануне меняются только время и точка — до 00:00, сколько угодно раз.</Notice>
          )}
          {mode === "create" && day.is_today && (
            <Notice tone="wait">Запись на сегодня срочная: администратор подтвердит её в боте.</Notice>
          )}
          {mode === "create" && template && (
            <p className="text-sm text-muted-foreground">Как в прошлый раз — поменяйте, если нужно</p>
          )}
          {blocked && (
            <Notice tone="cancel">
              Сначала включи статус «Работаю».{" "}
              <button className="font-semibold underline underline-offset-2" onClick={onOpenProfile}>
                Открыть профиль
              </button>
            </Notice>
          )}
          <ShiftForm
            form={form}
            onChange={setForm}
            pricing={pricing}
            locations={locations}
            points={points}
            load={day.points_load}
            limits={day.points_limit}
            ownLocation={mode === "edit" ? shift?.location : null}
            disabled={blocked}
            volumeLocked={volumeLocked}
            pointLocked={pointLocked}
            date={day.date}
          />
        </div>
      ) : (
        shift && <ShiftView shift={shift} />
      )}

      {mode === "create" && closed && (
        <Notice tone="muted">
          Отметить завтрашний день можно было до {deadlineTime(day.deadline)}. С 00:00 можно попроситься на сегодня — срочной записью,
          её подтвердит администратор.
        </Notice>
      )}
      {!formMode && mode !== "contact" && <DeadlineNote day={day} shift={shift} />}

      {mode === "contact" && shift && (
        <div className="row-in space-y-3 rounded-2xl bg-muted/60 p-4">
          <p className="text-sm">
            Смена не изменится сама — администратор получит сообщение со сменой и вашим объяснением и решит.
          </p>
          <textarea rows={3} autoFocus value={message} onChange={(e) => setMessage(e.target.value.slice(0, 500))}
                    placeholder="Что случилось и что нужно поменять"
                    className="w-full resize-none rounded-xl border-0 bg-card px-3 py-2.5 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
          <div className="flex gap-2">
            <Button variant="ghost" className="h-11 rounded-xl" onClick={() => setMode("view")}>Назад</Button>
            <Button className="press h-11 flex-1 rounded-xl font-semibold" disabled={!!busy || message.trim().length < 3}
                    onClick={async () => {
                      try {
                        if (await run("contact", (k) => api.contactAdmin(shift.id, message.trim(), k), "Сообщение отправлено администратору")) {
                          setMessage("");
                          setMode("view");
                        }
                      } catch {
                        /* toast shown */
                      }
                    }}>
              {busy === "contact" && <LoaderCircle className="animate-spin" />} Отправить
            </Button>
          </div>
        </div>
      )}

      {!formMode && shift && <ReportBlock shift={shift} pricing={pricing} onChanged={onChanged} />}

      <div className="space-y-2.5">
        {formMode && !gate && (
          <>
            <Button size="lg" className="press h-14 w-full rounded-2xl text-base font-semibold" onClick={submit} disabled={!!busy || blocked}>
              {busy && busy !== "off" && <LoaderCircle className="animate-spin" />}
              {submitLabel()}
            </Button>
            {/* 25.12 (ТЗ «Пешеходы» №12): запрос индивидуального разрешения доступен с любого дня, не только
                когда лимит заполнен (кнопка после 409 осталась) — объём из формы подставляется в заявку */}
            {mode === "create" && limit && (
              <Button
                size="lg"
                variant="secondary"
                className="press h-12 w-full rounded-2xl text-[15px] font-semibold"
                onClick={() => setRequesting(true)}
              >
                Запросить разрешение
              </Button>
            )}
            {mode === "create" && (
              <Button
                size="lg"
                variant="secondary"
                className="press h-12 w-full rounded-2xl text-[15px] font-semibold"
                disabled={!!busy || !working}
                onClick={() => act("off", (k) => api.preDeclareOff(day.date, k), "Отмечен выходной")}
              >
                {busy === "off" && <LoaderCircle className="animate-spin" />}
                Отметить выходной
              </Button>
            )}
            {(mode === "edit" || mode === "restore") && (
              <Button variant="ghost" className="h-11 w-full rounded-2xl" onClick={() => setMode("view")}>
                Назад
              </Button>
            )}
          </>
        )}

        {!formMode && mode !== "contact" && shift && (
          <>
            {shift.can_restore && (
              <Button
                size="lg"
                className="press h-14 w-full rounded-2xl text-base font-semibold"
                onClick={() => {
                  setForm(initialForm(prefillFrom(shift)));
                  setMode("restore");
                }}
              >
                Передумал, выйду
              </Button>
            )}
            {shift.can_clear_off && (
              <Button
                size="lg"
                className="press h-14 w-full rounded-2xl text-base font-semibold"
                disabled={!!busy}
                onClick={() => act("clear", (k) => api.clearOff(shift.id, k), "Выходной снят")}
              >
                {busy === "clear" && <LoaderCircle className="animate-spin" />}
                Передумал, выйду
              </Button>
            )}
            {shift.can_edit && (
              <Button
                size="lg"
                variant="secondary"
                className="press h-12 w-full rounded-2xl text-[15px] font-semibold"
                onClick={() => {
                  setForm(initialForm(prefillFrom(shift)));
                  setMode("edit");
                }}
              >
                {shift.volume_open ? (pointLocked ? "Изменить время или объём" : "Изменить время, точку или объём") : "Изменить время или точку"}
              </Button>
            )}
            {shift.can_cancel && (
              <Button
                size="lg"
                variant="ghost"
                disabled={!!busy}
                onClick={() => setConfirm("cancel")}
                className="press h-12 w-full rounded-2xl text-[15px] font-semibold text-cancel hover:bg-cancel-soft hover:text-cancel"
              >
                {busy === "cancel" && <LoaderCircle className="animate-spin" />}
                Беру выходной
              </Button>
            )}
            {shift.can_contact_admin && (
              <Button
                size="lg"
                variant="secondary"
                className="press h-12 w-full rounded-2xl text-[15px] font-semibold"
                onClick={() => setMode("contact")}
              >
                Связаться с администратором
              </Button>
            )}
          </>
        )}
      </div>

      {limit && (
        <RequestSheet day={day} limit={limit} open={requesting} prefill={form.volume}
                      points={points}
                      onClose={() => setRequesting(false)} onDone={onChanged} />
      )}

      <AlertDialog open={confirm === "cancel"} onOpenChange={(o) => !o && setConfirm(null)}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Взять выходной?</AlertDialogTitle>
            <AlertDialogDescription>
              Смена отменится, а день станет выходным — коллеги это увидят, администраторы получат уведомление.
              До {shift ? deadlineTime(shift.deadline) : "22:00"} накануне можно передумать и вернуться в график.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Оставить</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              className="rounded-xl"
              onClick={() => shift && act("cancel", (k) => api.cancel(shift.id, k), "Выходной отмечен, смена отменена")}
            >
              Беру выходной
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

    </div>
  );
}

function ShiftView({ shift }: { shift: Shift }) {
  const status = shift.status;
  if (status === "pre_declared_off") {
    return <Notice tone="muted">Ты отметил этот день как выходной. Коллеги это видят.</Notice>;
  }
  const struck = status === "cancelled" || status === "finally_cancelled" || status === "rejected_by_admin";
  const bonus = shift.location_bonus;
  // «сейчас у тебя X»: the paid pieces — the approved fact (a report still waiting isn't paid yet)
  const paid = shift.report_state === "approved" ? shift.fact_volume ?? 0 : 0;
  return (
    <div className="space-y-4">
      <div className={cn(struck && "opacity-55")}>
        <p className={cn("font-display text-[2rem] leading-none font-semibold tabular", struck && "line-through decoration-2")}>
          {timeRange(shift)}
        </p>
        <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 text-[15px]">
          <Fact label="Точка">
            <span className="inline-flex items-center gap-1.5">
              <MapPin className="size-4 text-muted-foreground" />
              {shift.location ?? "ещё не назначена"}
            </span>
          </Fact>
          <Fact label="Объём">{shift.volume != null ? `${shift.volume} шт.` : "уточняется"}</Fact>
          {shift.training ? (
            <Fact label="Оплата">Учебная смена — не оплачивается</Fact>
          ) : (
            <>
              {shift.rate != null && (
                <Fact label="Ставка">
                  {shift.rate} ₽ за шт.
                  {shift.lazy && <span className="block text-xs text-wait">налог на лень</span>}
                </Fact>
              )}
              {!struck && shift.expected_pay != null && <Fact label="План заработка">{rub(shift.expected_pay)}</Fact>}
              {/* 19.11: the point's allowance in the earnings plan — the next step to reach */}
              {!struck && bonus?.weekday_ok && bonus.next && (
                <Fact label="Надбавка">
                  <span className="text-go">+ {rub(bonus.next.amount)}</span>
                  <span className="block text-xs font-normal text-muted-foreground">при {bonus.next.from}+ шт. оплач.</span>
                </Fact>
              )}
            </>
          )}
        </dl>
      </div>
      {!struck && !shift.training && bonus && (
        // 19.11: the allowance plate as of this day — honest when the weekday isn't one of its own
        <Notice tone={bonus.weekday_ok ? "go" : "muted"}>
          <span className="flex items-start gap-1.5 font-medium">
            <Coins className="mt-0.5 size-4 shrink-0" />
            <span>{bonusText({ tiers: bonus.tiers, days: bonus.days })}</span>
          </span>
          {!bonus.weekday_ok ? (
            <span className="block">В этот день надбавка не действует — действует только: {weekdaysText(bonus.days)}.</span>
          ) : bonus.next ? (
            <span className="block">
              до бонуса {rub(bonus.next.amount)}: {bonus.next.from} оплаченных, сейчас у тебя {paid}
              {shift.report_state === "approved" ? "" : " — отчёт ещё не принят"}
              {bonus.reached ? `; ступень «от ${bonus.reached.from}» уже взята` : ""}.
            </span>
          ) : (
            <span className="block">Все ступени достигнуты — надбавка {rub(bonus.reached?.amount ?? 0)}.</span>
          )}
        </Notice>
      )}
      {status === "awaiting_approval" && (
        <Notice tone="wait">Администратор ещё не ответил на срочную заявку. Статус обновится сам.</Notice>
      )}
      {status === "cancelled" && shift.can_restore && (
        <Notice tone="muted">Ты взял выходной — смена отменена. Передумаешь до {shift.deadline?.slice(11, 16) ?? "22:00"} накануне — нажми «Передумал, выйду».</Notice>
      )}
      {status === "cancelled" && !shift.can_restore && (
        <Notice tone="cancel">Ты взял выходной — смена отменена. Вернуться на этот день можно только через администратора.</Notice>
      )}
      {status === "finally_cancelled" && (
        <Notice tone="cancel">
          {shift.penalty_amount != null ? `Штраф ${rub(shift.penalty_amount)}. ` : "Сумму штрафа назначит администратор. "}
          Изменить этот день можно только через администратора.
        </Notice>
      )}
      {status === "rejected_by_admin" && <Notice tone="muted">Руководитель не подтвердил выход на этот день.</Notice>}
    </div>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 font-semibold">{children}</dd>
    </div>
  );
}

const TONES = {
  wait: "bg-wait-soft",
  cancel: "bg-cancel-soft",
  muted: "bg-muted",
  go: "bg-go-soft",  // 19.11: the point's allowance plate
};

export function Notice({ tone, children }: { tone: keyof typeof TONES; children: React.ReactNode }) {
  return <div className={cn("rounded-2xl px-4 py-3 text-sm leading-relaxed", TONES[tone])}>{children}</div>;
}
