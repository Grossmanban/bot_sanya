import type { PointBonus, Shift, ShiftStatus } from "./api";

export const WEEKDAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"];
export const WEEKDAYS_SHORT = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];
const MONTHS_SHORT = ["янв.", "февр.", "мар.", "апр.", "мая", "июн.", "июл.", "авг.", "сент.", "окт.", "нояб.", "дек."];
const MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];

// Dates come from the API as YYYY-MM-DD in Moscow time; parse them as plain calendar dates.
export function parseDay(iso: string) {
  const [y, m, d] = iso.split("-").map(Number);
  return { y, m, d, weekday: (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7 };
}

export const ddmm = (iso: string) => {
  const { d, m } = parseDay(iso);
  return `${String(d).padStart(2, "0")}.${String(m).padStart(2, "0")}`;
};

export const shortDate = (iso: string) => {
  const { d, m, weekday } = parseDay(iso);
  return `${WEEKDAYS_SHORT[weekday]}, ${d} ${MONTHS_SHORT[m - 1]}`;
};

export const longDate = (iso: string) => {
  const { d, m, weekday } = parseDay(iso);
  return `${WEEKDAYS[weekday]}, ${d} ${MONTHS_SHORT[m - 1]}`;
};

export const dayMonth = (iso: string) => {
  const { d, m } = parseDay(iso);
  return `${d} ${MONTHS_GEN[m - 1]}`;
};

/** "12–18 окт." or "29 сент. – 5 окт." */
export const weekRange = (start: string, end: string) => {
  const a = parseDay(start);
  const b = parseDay(end);
  if (a.m === b.m) return `${a.d}–${b.d} ${MONTHS_SHORT[b.m - 1]}`;
  return `${a.d} ${MONTHS_SHORT[a.m - 1]} – ${b.d} ${MONTHS_SHORT[b.m - 1]}`;
};

export const addDays = (iso: string, days: number) => {
  const { y, m, d } = parseDay(iso);
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10);
};

export const rub = (n: number) => `${n.toLocaleString("ru-RU")}\u00a0₽`;

export function plural(n: number, one: string, few: string, many: string) {
  const a = n % 10;
  const b = n % 100;
  if (a === 1 && b !== 11) return one;
  if (a >= 2 && a <= 4 && (b < 12 || b > 14)) return few;
  return many;
}

export type DayState = ShiftStatus | "none";

export interface StatusMeta {
  label: string;
  /** text colour */
  text: string;
  /** small dot */
  dot: string;
  /** soft pill background */
  soft: string;
  /** shift bar on the day line */
  bar: string;
}

export const STATUS_META: Record<DayState, StatusMeta> = {
  none: { label: "Не отмечен", text: "text-muted-foreground", dot: "bg-idle", soft: "bg-muted", bar: "" },
  active: { label: "Выхожу", text: "text-go", dot: "bg-go", soft: "bg-go-soft", bar: "bg-go" },
  restored: { label: "Выхожу", text: "text-go", dot: "bg-go", soft: "bg-go-soft", bar: "bg-go" },
  awaiting_approval: { label: "Ждёт решения", text: "text-wait", dot: "bg-wait", soft: "bg-wait-soft", bar: "bg-wait" },
  pre_declared_off: { label: "Выходной", text: "text-off", dot: "bg-off", soft: "bg-muted", bar: "" },
  cancelled: {
    label: "Взят выходной",
    text: "text-cancel",
    dot: "bg-cancel",
    soft: "bg-cancel-soft",
    bar: "border-[1.5px] border-dashed border-cancel bg-cancel-soft",
  },
  finally_cancelled: {
    label: "Выходной со штрафом",
    text: "text-final",
    dot: "bg-final",
    soft: "bg-cancel-soft",
    bar: "border-[1.5px] border-dashed border-final bg-cancel-soft",
  },
  rejected_by_admin: {
    label: "Отклонено",
    text: "text-muted-foreground",
    dot: "bg-idle",
    soft: "bg-muted",
    bar: "border-[1.5px] border-dashed border-idle",
  },
};

export const dayState = (shift: Shift | null): DayState => shift?.status ?? "none";

/** 19.11: a shift assigned by its point alone has no time yet — said so instead of a dash */
export const timeRange = (s: { start_time: string | null; end_time: string | null }) =>
  s.start_time && s.end_time ? `${s.start_time}–${s.end_time}` : "время уточняется";

/* 19.11: «Надбавка за точку» — the texts of the steps and their weekdays (shared by the points editor,
   the shift form, the day sheet and «Распределение по точкам») */

/** The allowance's days as a text: «пн–ср» when they run in a row, «пн, ср, пт» otherwise, «ежедневно» for all seven. */
export function weekdaysText(days: number[]): string {
  const sorted = [...days].sort((a, b) => a - b);
  if (sorted.length === 7) return "ежедневно";
  if (!sorted.length) return "дни не выбраны";
  const last = sorted[sorted.length - 1];
  if (sorted.length === last - sorted[0] + 1) return sorted.length === 1 ? WEEKDAYS_SHORT[sorted[0]] : `${WEEKDAYS_SHORT[sorted[0]]}–${WEEKDAYS_SHORT[last]}`;
  return sorted.map((d) => WEEKDAYS_SHORT[d]).join(", ");
}

/** The steps as a text. Full: «от 21 оплач. → 500 ₽, от 28 оплач. → 1 000 ₽»; short (the badges): the later steps
 * keep «от» and drop «оплач.» — «от 21 оплач. → 500 ₽, от 28 → 1 000 ₽». */
export function tiersText(tiers: { from: number; amount: number }[], short = false): string {
  return tiers.map((t, i) => `от ${t.from}${!short || i === 0 ? " оплач." : ""} → ${rub(t.amount)}`).join(", ");
}

/** With 30% of the done pieces rejected, a threshold in PAID pieces takes this many done ones: 21 paid ≈ 30 done. */
export const donePieces = (paid: number) => (paid > 0 ? Math.ceil(Math.round((paid / 0.7) * 100) / 100) : 0);

/** The badge of a point with an allowance — «Надбавка: от 21 оплач. → 500 ₽, от 28 → 1 000 ₽ (пн–ср)»; null — none. */
export function bonusText(bonus?: PointBonus | null): string | null {
  if (!bonus?.tiers.length) return null;
  return `Надбавка: ${tiersText(bonus.tiers, true)}${bonus.days.length ? ` (${weekdaysText(bonus.days)})` : ""}`;
}

/** 19.11: a shift's point and volume for one-line captions — honest when the point isn't assigned yet (the
 * setting «Запретить самостоятельно выбирать точку») or the shift was made by its point alone (no volume yet). */
export function planText(s: { location: string | null; volume: number | null }, fact?: number | null): string {
  const parts = [s.location || "точка не назначена"];
  if (s.volume != null) parts.push(fact != null ? `план ${s.volume}, факт ${fact} шт.` : `${s.volume} шт.`);
  else parts.push(fact != null ? `факт ${fact} шт.` : "объём уточняется");
  return parts.join(", ");
}

export const isGoing = (s: Shift | null) => !!s && (s.status === "active" || s.status === "restored");

/** 10.12: the pay of a shift whose report is accepted — the rouble twin of the limits' «Сделано» (the same states
 *  as `limits.ACCEPTED` on the server). 0 while the report waits, for a trainee's shift and without a fact. */
const ACCEPTED_REPORT: readonly string[] = ["approved", "auto_approved", "approved_team"];
export const accepted = (s: Shift | null | undefined) => !!s && ACCEPTED_REPORT.includes(s.report_state ?? "");
export const earnedPay = (s: Shift | null | undefined) => (s && accepted(s) && !s.training && s.fact_pay != null ? s.fact_pay : 0);

/** «не работает 12 дн.» — how long a person has been off (null — just today or unknown). */
export function offFor(days: number | null | undefined): string | null {
  if (days == null) return null;
  if (days === 0) return "с сегодня";
  return `${days} ${plural(days, "день", "дня", "дней")}`;
}
