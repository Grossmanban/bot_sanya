"use client";

import { useEffect, useMemo, useState } from "react";
import { Archive, BarChart3, Coins, FileSpreadsheet, LoaderCircle, Plus, RotateCcw, Send, Trash2 } from "lucide-react";
import { toast } from "sonner";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { api, type AdminPoint, type PointBonus, type ScheduleSettings, type SettingsResponse, type User } from "@/lib/api";
import { WEEKDAYS, WEEKDAYS_SHORT, bonusText, donePieces, plural, tiersText } from "@/lib/format";
import { useCan, useProductsEnabled } from "@/lib/caps";
import { useAction, useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { GlobalLinkCard, HeaderTitleCard, ReasonsCard, TextsCard } from "./templates-section";
import { PointFacts, PointStatsDrawer, RatingChips, RatingEditor, WeekdayLimits } from "./point-stats";

const field = "h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none focus:ring-2 focus:ring-ring/25";

/* ---------------------------------------------------------------- Excel export */

export function ExportCard({ from, to, user }: { from: string; to: string; user: User | null }) {
  const { busy, run } = useAction();
  return (
    <section className="flex flex-wrap items-center gap-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <span className="grid size-11 place-items-center rounded-2xl bg-go-soft text-go">
        <FileSpreadsheet className="size-5" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="font-semibold">Выгрузка в Excel</p>
        <p className="text-sm text-muted-foreground">
          {user ? `${user.name}` : "Вся команда"}: итоги, смены и штрафы за выбранный период. Файл придёт в бот.
        </p>
      </div>
      <Button
        className="press h-11 w-full rounded-2xl font-semibold sm:w-auto sm:px-5"
        disabled={!!busy}
        onClick={async () => {
          try {
            await run("export", () => api.admin.exportXlsx(from, to, user?.id), "Файл отправлен в бот");
          } catch {
            /* toast shown */
          }
        }}
      >
        {busy ? <LoaderCircle className="animate-spin" /> : <Send />} Отправить файл
      </Button>
    </section>
  );
}

/* ---------------------------------------------------------------- points */

/* 19.11: «Надбавка за точку» — steps «от N оплаченных штук → R ₽ за день» acting on chosen weekdays.
   Any row may be added, removed and edited; the server sorts them by «от» (five at most) and an empty list
   means there is no allowance. The rows are typed as strings, like the ladders' ones. */
type TierInput = { from: string; amount: string };

const MAX_TIERS = 5;
const num = (v: string, max = 6) => v.replace(/\D/g, "").slice(0, max);

const toTiers = (bonus?: PointBonus): TierInput[] => (bonus?.tiers ?? []).map((t) => ({ from: String(t.from), amount: String(t.amount) }));
/** only the rows with both numbers; sorted by «от», as the server keeps them */
const cleanTiers = (tiers: TierInput[]) =>
  tiers.filter((t) => t.from !== "" && t.amount !== "")
    .map((t) => ({ from: Number(t.from), amount: Number(t.amount) })).sort((a, b) => a.from - b.from);
const sameBonus = (tiers: TierInput[], days: number[], bonus?: PointBonus) => {
  const clean = cleanTiers(tiers), sorted = [...days].sort((a, b) => a - b);
  return JSON.stringify(clean) === JSON.stringify(bonus?.tiers ?? []) && (!clean.length || JSON.stringify(sorted) === JSON.stringify([...(bonus?.days ?? [])].sort((a, b) => a - b)));
};

function BonusEditor({ tiers, setTiers, days, setDays }: {
  tiers: TierInput[]; setTiers: (t: TierInput[]) => void; days: number[]; setDays: (d: number[]) => void;
}) {
  const preview = cleanTiers(tiers);
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        Строка читается «от N оплаченных штук → R ₽ за день». Достигнутая ступень платит целиком и не складывается
        с нижними: при «от 21 → 500 ₽, от 28 → 1 000 ₽» сделавший 28 получает 1 000 ₽. Пороги — в оплаченных штуках
        за день; надбавка приходит бонусом к ближайшей выплате.
      </p>
      <ul className="space-y-2.5">
        {tiers.map((t, i) => (
          <li key={i} className="space-y-1">
            <div className="flex items-center gap-2 whitespace-nowrap text-sm">
              <span className="text-muted-foreground">от</span>
              <input inputMode="numeric" aria-label="Порог ступени, оплаченных штук" value={t.from}
                     onChange={(e) => setTiers(tiers.map((x, j) => (j === i ? { ...x, from: num(e.target.value, 4) } : x)))}
                     className="h-9 w-16 shrink-0 rounded-lg border-0 bg-muted px-2 text-center text-sm tabular outline-none" />
              <span className="text-muted-foreground">оплач. →</span>
              <input inputMode="numeric" aria-label="Сумма ступени, ₽ за день" value={t.amount}
                     onChange={(e) => setTiers(tiers.map((x, j) => (j === i ? { ...x, amount: num(e.target.value, 6) } : x)))}
                     className="h-9 min-w-0 flex-1 rounded-lg border-0 bg-muted px-2 text-sm tabular outline-none" />
              <span className="text-muted-foreground">₽</span>
              <button aria-label="Убрать ступень" onClick={() => setTiers(tiers.filter((_, j) => j !== i))}
                      className="press ml-auto grid size-8 shrink-0 place-items-center rounded-lg text-muted-foreground hover:bg-muted">
                <Trash2 className="size-4" />
              </button>
            </div>
            <p className="pl-1 text-xs text-muted-foreground tabular">
              {Number(t.from) > 0 ? `≈ ${donePieces(Number(t.from))} выполненных при отклоняемости 30%` : "укажите порог в оплаченных штуках"}
            </p>
          </li>
        ))}
      </ul>
      {tiers.length < MAX_TIERS ? (
        <Button variant="secondary" size="sm" className="press h-9 rounded-xl"
                onClick={() => setTiers([...tiers, { from: "", amount: "" }])}>
          <Plus /> Ступень
        </Button>
      ) : (
        <p className="text-xs text-muted-foreground">Пять ступеней — предел.</p>
      )}
      <div>
        <span className="block text-xs text-muted-foreground">Дни недели действия</span>
        <div className="mt-1.5 grid grid-cols-7 gap-1.5">
          {WEEKDAYS_SHORT.map((w, d) => {
            const on = days.includes(d);
            return (
              <button key={w} type="button" aria-pressed={on} aria-label={`${w}: ${on ? "надбавка действует" : "надбавка не действует"}`}
                      onClick={() => setDays(on ? days.filter((x) => x !== d) : [...days, d])}
                      className={cn("press h-9 min-w-0 rounded-xl px-1 text-sm font-semibold",
                        on ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                {w}
              </button>
            );
          })}
        </div>
      </div>
      <p className="text-xs text-muted-foreground">
        {!preview.length ? "Ступеней нет — надбавки на точке нет."
          : <>Как увидит сотрудник: <span className="text-foreground">{bonusText({ tiers: preview, days })}</span></>}
      </p>
    </div>
  );
}

export function PointsSection() {
  // no refresh on opening the section again: a point's allowance being edited is compared with the loaded one
  const { data, reload } = useLoad(() => api.admin.points(), [], false);
  const [name, setName] = useState("");
  const [capacity, setCapacity] = useState("");
  const [newTiers, setNewTiers] = useState<TierInput[]>([]);
  const [newDays, setNewDays] = useState<number[]>([]);
  const { busy, run } = useAction();

  async function add() {
    if (!name.trim()) {
      toast.error("Напишите название точки");
      return;
    }
    try {
      const tiers = cleanTiers(newTiers);
      const point = await run("add", () => api.admin.createPoint(name.trim(), capacity ? Number(capacity) : null,
        tiers.length ? { tiers, days: newDays } : null), "Точка добавлена");
      if (point && tiers.length && !newDays.length) toast("Надбавка сохранена без дней недели — выберите дни, чтобы она действовала");
      setName("");
      setCapacity("");
      setNewTiers([]);
      setNewDays([]);
      await reload();
    } catch {
      /* toast shown */
    }
  }

  const active = data?.items.filter((p) => p.active) ?? [];
  const hidden = data?.items.filter((p) => !p.active) ?? [];
  const withBonus = active.filter((p) => p.bonus?.tiers.length).length;

  return (
    <div className="space-y-4">
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div>
          <h2 className="font-semibold">Новая точка</h2>
          <p className="text-sm text-muted-foreground">
            Когда в списке есть точки, сотрудники выбирают точку из него, а не вводят текстом. Лимит — сколько человек может выйти на точку в один день; пусто — без лимита.
          </p>
        </div>
        <div className="grid grid-cols-[1fr_7rem] gap-2">
          <input className={field} placeholder="Например, Европа" maxLength={100} value={name}
                 onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && add()} />
          <input className={cn(field, "text-center")} inputMode="numeric" placeholder="Лимит" aria-label="Лимит людей, пусто — без лимита" value={capacity}
                 onChange={(e) => setCapacity(e.target.value.replace(/\D/g, "").slice(0, 3))} />
        </div>
        <details className="rounded-2xl bg-muted/50 p-4">
          <summary className="cursor-pointer text-sm font-semibold">
            Надбавка за точку{newTiers.length ? `: ${tiersText(cleanTiers(newTiers), true)}` : " — не задана"}
          </summary>
          <div className="mt-3">
            <BonusEditor tiers={newTiers} setTiers={setNewTiers} days={newDays} setDays={setNewDays} />
          </div>
        </details>
        <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy} onClick={add}>
          {busy === "add" ? <LoaderCircle className="animate-spin" /> : <Plus />} Добавить точку
        </Button>
      </section>

      {!data ? (
        <Skeleton className="h-40 rounded-3xl" />
      ) : (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <h2 className="px-5 pt-5 pb-2 font-semibold md:px-6">
            Точки <span className="text-muted-foreground">{active.length}</span>
            {withBonus > 0 && (
              <span className="ml-2 inline-flex items-center gap-1 rounded-full bg-go-soft px-2.5 py-0.5 text-xs font-semibold text-go">
                <Coins className="size-3.5" /> надбавка на {withBonus}
              </span>
            )}
            {data.auto_rating && (
              <span className="ml-2 inline-flex items-center gap-1 rounded-full bg-wait-soft px-2.5 py-0.5 text-xs font-semibold text-wait">
                оценки ставит система
              </span>
            )}
          </h2>
          {active.length === 0 && (
            <p className="px-5 pb-5 text-sm text-muted-foreground md:px-6">Пока точек нет: сотрудники вводят точку текстом.</p>
          )}
          <ul className="divide-y">
            {[...active, ...hidden].map((p) => (
              <PointRow key={p.id} point={p} auto={!!data.auto_rating} onChanged={reload} />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function PointRow({ point, auto, onChanged }: { point: AdminPoint; auto: boolean; onChanged: () => Promise<void> }) {
  const [name, setName] = useState(point.name);
  const [capacity, setCapacity] = useState(point.capacity ? String(point.capacity) : "");
  const [bonusOpen, setBonusOpen] = useState(false);
  // 11.12: the ratings and the limits of the weekdays, and the statistics screen
  const [ratingOpen, setRatingOpen] = useState(false);
  const [limitsOpen, setLimitsOpen] = useState(false);
  const [stats, setStats] = useState(false);
  const [tiers, setTiers] = useState<TierInput[]>(() => toTiers(point.bonus));
  const [days, setDays] = useState<number[]>(() => [...(point.bonus?.days ?? [])]);
  const { busy, run } = useAction();
  const dirty = name.trim() !== point.name || capacity !== (point.capacity ? String(point.capacity) : "");
  // the saved allowance comes back from the server sorted — show it as it is stored
  useEffect(() => {
    setTiers(toTiers(point.bonus));
    setDays([...(point.bonus?.days ?? [])]);
  }, [point.bonus]);
  const bonusDirty = !sameBonus(tiers, days, point.bonus);

  async function save(body: Parameters<typeof api.admin.updatePoint>[1], success: string, what = "save") {
    try {
      await run(what, () => api.admin.updatePoint(point.id, body), success);
      await onChanged();
    } catch {
      /* toast shown */
    }
  }

  async function saveBonus() {
    const clean = cleanTiers(tiers);
    if (clean.some((t) => t.from < 1 || t.amount < 1)) {
      toast.error("Порог и сумма ступени — числа от 1");
      return;
    }
    if (clean.length && !days.length) {
      toast.error("Выберите хотя бы один день недели — иначе надбавка нигде не действует");
      return;
    }
    try {
      await run("bonus", () => api.admin.updatePoint(point.id, { bonus: clean.length ? { tiers: clean, days } : null }),
                clean.length ? "Надбавка сохранена" : "Надбавка снята");
      setBonusOpen(false);
      await onChanged();
    } catch {
      /* toast shown */
    }
  }

  const badge = bonusText(point.bonus);
  const ownLimits = Object.entries(point.capacity_days ?? {});
  return (
    <li className={cn("space-y-2 px-5 py-3.5 md:px-6", !point.active && "opacity-55")}>
      <div className="grid grid-cols-[1fr_5.5rem] gap-2">
        <input className={cn(field, "h-11")} value={name} onChange={(e) => setName(e.target.value)} aria-label="Название точки" />
        <input className={cn(field, "h-11 text-center")} inputMode="numeric" placeholder="∞" value={capacity}
               aria-label="Лимит людей" onChange={(e) => setCapacity(e.target.value.replace(/\D/g, "").slice(0, 3))} />
      </div>
      <PointFacts point={point} />
      <div className="flex items-center justify-between gap-2">
        <label className="flex items-center gap-2 text-sm text-muted-foreground">
          <Switch
            checked={!!point.active}
            onCheckedChange={(on) => save({ active: on }, on ? "Точка снова в списке" : "Точка скрыта")}
          />
          {point.active ? "в списке" : "скрыта"}
        </label>
        {dirty && (
          <Button size="sm" className="press h-9 rounded-xl px-4" disabled={!!busy}
                  onClick={() =>
                    save(
                      capacity ? { name: name.trim(), capacity: Number(capacity) } : { name: name.trim(), clear_capacity: true },
                      "Точка сохранена",
                    )
                  }>
            {busy === "save" && <LoaderCircle className="animate-spin" />} Сохранить
          </Button>
        )}
      </div>
      {/* 11.12: the ratings of the weekdays — seven chips, the editor opens on tap (its own chips replace the row) */}
      <div className="space-y-2.5 rounded-2xl bg-muted/50 p-3">
        <div className="flex items-center justify-between gap-3">
          <span className="min-w-0 text-sm font-medium">Оценка по дням недели</span>
          <button type="button" className="press shrink-0 text-xs font-semibold text-muted-foreground" aria-expanded={ratingOpen}
                  onClick={() => setRatingOpen((v) => !v)}>{ratingOpen ? "Свернуть" : auto ? "Подробнее" : "Изменить"}</button>
        </div>
        <span className="block text-xs text-muted-foreground">
          {auto ? "ставит система по последним 90 дням" : "ставите вы — статистика подсказывает"}
        </span>
        {!ratingOpen && <RatingChips byDay={auto ? point.auto : point.rating} />}
        {ratingOpen && (
          <div className="row-in">
            <RatingEditor point={point} auto={auto} busy={busy} onSave={save} />
          </div>
        )}
      </div>
      {/* 11.12: the limits of the weekdays — the general limit stays above, here are the exceptions */}
      <div className="space-y-2.5 rounded-2xl bg-muted/50 p-3">
        <div className="flex items-center justify-between gap-3">
          <span className="min-w-0 text-sm font-medium">Лимит по дням недели</span>
          <button type="button" className="press shrink-0 text-xs font-semibold text-muted-foreground" aria-expanded={limitsOpen}
                  onClick={() => setLimitsOpen((v) => !v)}>{limitsOpen ? "Свернуть" : "Изменить"}</button>
        </div>
        <span className="block text-xs text-muted-foreground">
          {ownLimits.length
            ? `свои: ${ownLimits.map(([d, n]) => `${WEEKDAYS_SHORT[Number(d)]} — ${n}`).join(", ")} · остальные дни — `
                + (point.capacity ? `общий (${point.capacity})` : "без лимита")
            : `везде общий${point.capacity ? ` (${point.capacity})` : " — точка без лимита"}`}
        </span>
        {limitsOpen && (
          <div className="row-in">
            <WeekdayLimits point={point} busy={busy} onSave={save} />
          </div>
        )}
      </div>
      {/* 19.11: the allowance — a folded row with its summary, the editor opens on tap */}
      <button type="button" className="press flex w-full items-center gap-3 rounded-2xl bg-muted/50 px-3 py-2.5 text-left"
              aria-expanded={bonusOpen} onClick={() => setBonusOpen((v) => !v)}>
        <span className={cn("grid size-9 shrink-0 place-items-center rounded-xl", badge ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
          <Coins className="size-4" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-sm font-medium">Надбавка за точку</span>
          <span className="block text-xs text-muted-foreground">{badge ?? "нет — смены на точке оплачиваются как обычно"}</span>
        </span>
        <span className="shrink-0 text-xs font-semibold text-muted-foreground">{bonusOpen ? "Свернуть" : "Изменить"}</span>
      </button>
      {bonusOpen && (
        <div className="row-in space-y-3">
          <BonusEditor tiers={tiers} setTiers={setTiers} days={days} setDays={setDays} />
          {/* the button appears only when there is something to save — a disabled «Снять» on a point without an allowance read as enabled */}
          {bonusDirty && (
            <Button size="sm" className="press h-9 rounded-xl px-4" disabled={!!busy} onClick={saveBonus}>
              {busy === "bonus" && <LoaderCircle className="animate-spin" />}
              {cleanTiers(tiers).length ? "Сохранить надбавку" : "Снять надбавку"}
            </Button>
          )}
        </div>
      )}
      {/* 11.12: the point's statistics — outings, reports, people, the plan, every weekday and who works there */}
      <Button variant="secondary" className="press h-11 w-full rounded-2xl font-semibold" onClick={() => setStats(true)}>
        <BarChart3 /> Статистика точки
      </Button>
      {stats && <PointStatsDrawer point={point} onClose={() => setStats(false)} />}
    </li>
  );
}

/* ---------------------------------------------------------------- scheduled messages */

type Row = {
  title: string;
  text: string;
  enabled: keyof ScheduleSettings;
  time?: keyof ScheduleSettings;
  weekday?: keyof ScheduleSettings;
  delay?: keyof ScheduleSettings;
  /** minutes before the report deadline */
  lead?: keyof ScheduleSettings;
  /** who receives it */
  audience?: keyof ScheduleSettings;
  /** work days a week (ТЗ 12.4) */
  days?: keyof ScheduleSettings;
  /** a second time: the deadline after the reminder */
  deadline?: keyof ScheduleSettings;
  fixedDay?: string;
};

const AUDIENCES: { value: ScheduleSettings["report_digest_to"]; label: string }[] = [
  { value: "owners", label: "Владельцам" },
  { value: "admins", label: "Владельцам и администраторам" },
  { value: "staff", label: "+ тренерам (по своей сети)" },
];

const ROWS: Row[] = [
  { title: "Напоминание накануне", text: "Сотруднику: завтра выход, время, точка и кто ещё на точке.", enabled: "eve_reminder_enabled", time: "eve_reminder_time" },
  { title: "Распред на завтра", text: "Админам: готовый текст распреда для рабочего чата.", enabled: "auto_raspred_enabled", time: "auto_raspred_time" },
  { title: "График на следующую неделю", text: "Тем, кто работает, но ещё ничего не отметил на следующую неделю.", enabled: "week_reminder_enabled", time: "week_reminder_time", weekday: "week_reminder_weekday" },
  { title: "Запрос отчёта", text: "После конца смены бот попросит факт и скриншот.", enabled: "fact_request_enabled", delay: "fact_request_delay" },
  { title: "Напоминание об отчёте", text: "Сотруднику, если отчёт ещё не сдан: за отсутствие отчёта может быть штраф.", enabled: "report_reminder_enabled", lead: "report_reminder_lead" },
  { title: "Кто не сдал отчёт", text: "Список несданных отчётов за день, ожидающих проверки и неявок.", enabled: "report_digest_enabled", time: "report_digest_time", audience: "report_digest_to" },
  { title: "Общий факт: вечером", text: "Владельцам, если общий факт за сегодня ещё не введён.", enabled: "global_actual_evening_enabled", time: "global_actual_evening_time" },
  { title: "Общий факт: утром", text: "Владельцам, если общий факт за вчера так и не введён.", enabled: "global_actual_morning_enabled", time: "global_actual_morning_time" },
  { title: "Итоги недели", text: "Админам: план и факт по каждому и файл Excel за прошлую неделю.", enabled: "weekly_report_enabled", time: "weekly_report_time", fixedDay: "по понедельникам" },
  { title: "Общая норма выходов", text: "Кто за прошлую неделю вышел меньше нормы — заявка в «Дисциплину». Личная норма задаётся в карточке сотрудника («Команда») и проверяется, даже если общая выключена.", enabled: "attendance_check_enabled", time: "attendance_check_time", fixedDay: "по понедельникам", days: "weekly_attendance_quota" },
  { title: "Отметка графика на завтра", text: "Тем, у кого «Работаю», а на завтра нет ни смены, ни выходного: напоминание. Кто не отметит к сроку — нарушение в «Дисциплину» (по умолчанию 3 штрафные единицы × ставка или «Простить»). «Не работаю» не проверяется. В тот же срок фиксируется смена на завтра: объём и статус больше не меняются, время и точка — до 00:00.", enabled: "daily_mark_enabled", time: "daily_mark_reminder_time", deadline: "daily_mark_deadline" },
  { title: "Резервная копия базы", text: "Владельцам: файл базы данных каждый день.", enabled: "backup_enabled", time: "backup_time" },
];

export function SettingsSection() {
  const canRates = useCan("money"); // rates are money: owners only
  // no refresh on opening the section again: the unsaved switches are kept until «Сохранить настройки»
  const { data, setData } = useLoad(() => api.admin.settings(), [], false);
  const [cfg, setCfg] = useState<ScheduleSettings | null>(null);
  const { busy, run } = useAction();
  useEffect(() => {
    if (data) setCfg(data.settings);
  }, [data]);

  const dirty = useMemo(() => !!cfg && !!data && JSON.stringify(cfg) !== JSON.stringify(data.settings), [cfg, data]);

  if (!cfg || !data) return <Skeleton className="h-96 rounded-3xl" />;
  const set = (patch: Partial<ScheduleSettings>) => setCfg({ ...cfg, ...patch });

  async function save() {
    try {
      const res = await run("save", () => api.admin.saveSettings(cfg!), "Настройки сохранены");
      // the saved state becomes the reference too: «dirty» is counted against it. Earlier the reference stayed
      // the one loaded on open — the button did not go out after saving and «Всё сохранено» lied on a toggle back
      if (res) {
        setCfg(res.settings);
        setData((d) => (d ? { ...d, settings: res.settings } : d));
      }
    } catch {
      /* toast shown */
    }
  }

  return (
    <div className="space-y-4">
      <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
        <div className="px-5 pt-5 pb-1 md:px-6">
          <h2 className="font-semibold">Автоматические сообщения</h2>
          <p className="text-sm text-muted-foreground">Время московское. Каждое сообщение уходит один раз в день.</p>
        </div>
        <ul className="divide-y">
          {ROWS.map((r) => {
            const on = cfg[r.enabled] as boolean;
            return (
              <li key={r.enabled} className="space-y-3 px-5 py-4 md:px-6">
                <label className="flex cursor-pointer items-start gap-4">
                  <span className="flex-1">
                    <span className="block font-medium">{r.title}</span>
                    <span className="block text-sm text-muted-foreground">{r.text}</span>
                  </span>
                  <Switch checked={on} onCheckedChange={(v) => set({ [r.enabled]: v,
                    ...(r.days && v && !cfg[r.days] ? { [r.days]: 3 } : {}) } as Partial<ScheduleSettings>)} />
                </label>
                {on && (
                  <div className="flex flex-wrap items-center gap-2 text-sm">
                    {r.weekday && (
                      <select className="h-10 rounded-xl border-0 bg-muted px-3 outline-none" value={cfg[r.weekday] as number}
                              onChange={(e) => set({ [r.weekday!]: Number(e.target.value) } as Partial<ScheduleSettings>)}>
                        {WEEKDAYS.map((w, i) => (
                          <option key={w} value={i}>{w}</option>
                        ))}
                      </select>
                    )}
                    {r.days && (
                      <label className="flex items-center gap-2 text-muted-foreground">
                        не меньше
                        <select className="h-10 rounded-xl border-0 bg-muted px-3 text-foreground outline-none" value={(cfg[r.days] as number) || 3}
                                onChange={(e) => set({ [r.days!]: Number(e.target.value) } as Partial<ScheduleSettings>)}>
                          {[1, 2, 3, 4, 5, 6, 7].map((n) => (
                            <option key={n} value={n}>{n}</option>
                          ))}
                        </select>
                        {plural((cfg[r.days] as number) || 3, "дня", "дней", "дней")} в неделю,
                      </label>
                    )}
                    {r.fixedDay && <span className="text-muted-foreground">{r.fixedDay}</span>}
                    {r.time && r.deadline && <span className="text-muted-foreground">напомнить в</span>}
                    {r.time && (
                      <input type="time" className="h-10 rounded-xl border-0 bg-muted px-3 tabular outline-none" value={cfg[r.time] as string}
                             onChange={(e) => e.target.value && set({ [r.time!]: e.target.value } as Partial<ScheduleSettings>)} />
                    )}
                    {r.deadline && (
                      <label className="flex items-center gap-2 text-muted-foreground">
                        срок до
                        <input type="time" className="h-10 rounded-xl border-0 bg-muted px-3 text-foreground tabular outline-none"
                               value={cfg[r.deadline] as string}
                               onChange={(e) => e.target.value && set({ [r.deadline!]: e.target.value } as Partial<ScheduleSettings>)} />
                      </label>
                    )}
                    {r.delay && (
                      <label className="flex items-center gap-2 text-muted-foreground">
                        через
                        <input inputMode="numeric" className="h-10 w-16 rounded-xl border-0 bg-muted text-center text-foreground tabular outline-none"
                               value={String(cfg[r.delay])}
                               onChange={(e) => set({ [r.delay!]: Math.min(240, Number(e.target.value.replace(/\D/g, "") || 0)) } as Partial<ScheduleSettings>)} />
                        мин после конца смены
                      </label>
                    )}
                    {r.lead && (
                      <label className="flex items-center gap-2 text-muted-foreground">
                        за
                        <select className="h-10 rounded-xl border-0 bg-muted px-3 text-foreground outline-none" value={cfg[r.lead] as number}
                                onChange={(e) => set({ [r.lead!]: Number(e.target.value) } as Partial<ScheduleSettings>)}>
                          {[30, 60, 120, 180, 240, 360].map((m) => (
                            <option key={m} value={m}>{m < 60 ? `${m} мин` : `${m / 60} ч`}</option>
                          ))}
                        </select>
                        до срока сдачи
                      </label>
                    )}
                    {r.audience && (
                      <select className="h-10 rounded-xl border-0 bg-muted px-3 outline-none" value={cfg[r.audience] as string}
                              onChange={(e) => set({ [r.audience!]: e.target.value } as Partial<ScheduleSettings>)}>
                        {AUDIENCES.map((a) => (
                          <option key={a.value} value={a.value}>{a.label}</option>
                        ))}
                      </select>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      </section>
      {/* 01.12: team daily volume limits — the whole team's ceiling per day, exceptions via «Смены → Лимиты» */}
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div>
          <span className="block font-medium">Командные лимиты объёма</span>
          <span className="block text-sm text-muted-foreground">
            Максимум штук на день для всей команды в «Графике». Недельный лимит — сумма дневных, считается сам.
            При нуле свободного объёма обычная запись закрывается, сотрудник может запросить индивидуальное
            разрешение («Смены → Лимиты»). Если снизить лимит ниже уже набранного — записи не трогаются,
            превышение видно в «Графике».
          </span>
        </div>
        <label className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1 text-sm">Включить лимиты</span>
          <Switch checked={cfg.team_limits_enabled} onCheckedChange={(v) => set({ team_limits_enabled: v })} />
        </label>
        {cfg.team_limits_enabled && (
          <>
            <label className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              Лимит на день (общий)
              <input inputMode="numeric" className="h-10 w-24 rounded-xl border-0 bg-muted text-center text-foreground tabular outline-none"
                     value={String(cfg.team_daily_limit)}
                     onChange={(e) => set({ team_daily_limit: Math.max(1, Math.min(100000, Number(e.target.value.replace(/\D/g, "") || 0))) })} />
              шт.
            </label>
            <div className="space-y-1.5">
              <span className="text-sm text-muted-foreground">Свои лимиты по дням недели (пусто — общий)</span>
              <div className="grid grid-cols-7 gap-1.5">
                {["пн", "вт", "ср", "чт", "пт", "сб", "вс"].map((w, i) => {
                  const days = cfg.team_limit_days ?? [null, null, null, null, null, null, null];
                  return (
                    <label key={w} className="space-y-1 text-center text-xs text-muted-foreground">
                      {w}
                      <input inputMode="numeric" placeholder="—"
                             className="h-10 w-full rounded-xl border-0 bg-muted text-center text-foreground tabular outline-none"
                             value={days[i] == null ? "" : String(days[i])}
                             onChange={(e) => {
                               const raw = e.target.value.replace(/\D/g, "").slice(0, 6);
                               const next = [...days];
                               next[i] = raw ? Math.max(1, Number(raw)) : null;
                               set({ team_limit_days: next.every((v) => v == null) ? null : next });
                             }} />
                    </label>
                  );
                })}
              </div>
            </div>
            <p className="text-sm text-muted-foreground">
              Лимит на неделю: <b className="tabular text-foreground">
                {(cfg.team_limit_days ?? Array.from({ length: 7 }, () => cfg.team_daily_limit))
                  .reduce((s: number, v) => s + (v ?? cfg.team_daily_limit), 0)} шт.
              </b>
            </p>
            <label className="flex cursor-pointer items-center gap-3">
              <span className="min-w-0 flex-1 text-sm">
                Показывать доступный объём сотрудникам
                <span className="block text-sm text-muted-foreground">Выкл — цифры остатка видят только владелец и админы; ограничения продолжают работать.</span>
              </span>
              <Switch checked={cfg.team_limits_show_remaining} onCheckedChange={(v) => set({ team_limits_show_remaining: v })} />
            </label>
          </>
        )}
      </section>
      {/* 01.12 LADDER: the career system and the two independent leaderboard protections (docs/tz-ladder.md) */}
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div>
          <span className="block font-medium">LADDER — статусы и LP</span>
          <span className="block text-sm text-muted-foreground">
            Карьерные статусы BROKE…PRIME, баллы LP, рейтинг и достижения. Выключено по умолчанию.
            Управление — «Карьера → LADDER» и «LP», право «Управление LP» — в карточке «Команды».
          </span>
        </div>
        <label className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1 text-sm">Включить LADDER</span>
          <Switch checked={cfg.ladder_enabled} onCheckedChange={(v) => set({ ladder_enabled: v })} />
        </label>
        {cfg.ladder_enabled && (
          <>
            <label className="flex cursor-pointer items-center gap-3">
              <span className="min-w-0 flex-1 text-sm">
                Запретить переход в профиль из рейтинга
                <span className="block text-sm text-muted-foreground">ФИО, статус и LP видны, но открыть профиль нельзя.</span>
              </span>
              <Switch checked={cfg.ladder_block_profiles} onCheckedChange={(v) => set({ ladder_block_profiles: v })} />
            </label>
            <label className="flex cursor-pointer items-center gap-3">
              <span className="min-w-0 flex-1 text-sm">
                Скрыть ФИО в рейтинге
                <span className="block text-sm text-muted-foreground">Вместо имени — «Сотрудник №N». Оба переключателя независимы.</span>
              </span>
              <Switch checked={cfg.ladder_hide_names} onCheckedChange={(v) => set({ ladder_hide_names: v })} />
            </label>
            <label className="flex cursor-pointer items-center gap-3">
              <span className="min-w-0 flex-1 text-sm">
                Статусные теги в Telegram-группах
                <span className="block text-sm text-muted-foreground">Боту нужно право «Управление тегами» (can_manage_tags) в каждой группе.</span>
              </span>
              <Switch checked={cfg.ladder_group_tags} onCheckedChange={(v) => set({ ladder_group_tags: v })} />
            </label>
          </>
        )}
      </section>
      {/* 10.12: новогоднее настроение — снег поверх экранов у всех; тумблер владельца */}
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div>
          <span className="block font-medium">Новогоднее настроение</span>
          <span className="block text-sm text-muted-foreground">
            Мягкий снег поверх экранов приложения у всех; после праздников выключите.
          </span>
        </div>
        <label className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1 text-sm">Снег поверх экранов</span>
          <Switch checked={!!cfg.festive_theme} onCheckedChange={(v) => set({ festive_theme: v })} />
        </label>
      </section>
      {/* 19.11: service notices may be grouped into one digest instead of pinging every time */}
      <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div>
          <span className="block font-medium">Служебные уведомления</span>
          <span className="block text-sm text-muted-foreground">
            «Встал в график», «взял выходной», заявки на изменение профиля и другие служебные — руководителям и
            тренерам. Карточки, где нужно решение (срочная заявка, финальная отмена, штраф, заявка на регистрацию),
            всегда приходят сразу.
          </span>
        </div>
        <label className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1 text-sm">Группировать в сводку</span>
          <Switch checked={cfg.staff_digest_enabled} onCheckedChange={(v) => set({ staff_digest_enabled: v })} />
        </label>
        {cfg.staff_digest_enabled && (
          <label className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            сводка не чаще, чем
            <select className="h-10 rounded-xl border-0 bg-muted px-3 text-foreground outline-none"
                    aria-label="Как часто присылать сводку" value={cfg.staff_digest_every_min}
                    onChange={(e) => set({ staff_digest_every_min: Number(e.target.value) })}>
              {[[15, "раз в 15 мин"], [30, "раз в 30 мин"], [60, "раз в час"], [120, "раз в 2 часа"],
                [180, "раз в 3 часа"], [360, "раз в 6 часов"], [720, "раз в 12 часов"], [1440, "раз в сутки"]]
                .map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
        )}
        <label className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1 text-sm">
            Без звука
            <span className="block text-sm text-muted-foreground">Служебные уведомления приходят без звука и вибрации.</span>
          </span>
          <Switch checked={cfg.staff_digest_silent} onCheckedChange={(v) => set({ staff_digest_silent: v })} />
        </label>
        <label className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1 text-sm">
            Тихие часы
            <span className="block text-sm text-muted-foreground">
              Ночью сводка только копится — всё придёт одним сообщением утром.
            </span>
          </span>
          <Switch checked={cfg.staff_digest_quiet} onCheckedChange={(v) => set({ staff_digest_quiet: v })} />
        </label>
        {cfg.staff_digest_quiet && (
          <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            {/* 10.12: «до» travels with its field — on a narrow screen «до» stayed at the end of the first line */}
            <span className="flex items-center gap-2">с
              <input type="time" aria-label="Начало тихих часов" className="h-10 rounded-xl border-0 bg-muted px-3 text-foreground tabular outline-none"
                     value={cfg.staff_digest_quiet_from}
                     onChange={(e) => e.target.value && set({ staff_digest_quiet_from: e.target.value })} />
            </span>
            <span className="flex items-center gap-2">до
              <input type="time" aria-label="Конец тихих часов" className="h-10 rounded-xl border-0 bg-muted px-3 text-foreground tabular outline-none"
                     value={cfg.staff_digest_quiet_to}
                     onChange={(e) => e.target.value && set({ staff_digest_quiet_to: e.target.value })} />
            </span>
          </div>
        )}
      </section>
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <label className="flex cursor-pointer items-start gap-4">
          <span className="flex-1">
            <span className="block font-medium">Имена коллег в графике</span>
            <span className="block text-sm text-muted-foreground">
              {cfg.show_colleague_names
                ? "Сотрудники видят, кто ещё выходит в их день."
                : "Сотрудники видят только, сколько человек выходит. Руководители видят имена всегда."}
            </span>
          </span>
          <Switch checked={cfg.show_colleague_names} onCheckedChange={(v) => set({ show_colleague_names: v })} />
        </label>
        {/* 08.12: two more independent toggles — colleagues' times and points */}
        <label className="flex cursor-pointer items-start gap-4">
          <span className="flex-1">
            <span className="block font-medium">Скрывать время начала работы</span>
            <span className="block text-sm text-muted-foreground">
              {cfg.hide_colleague_times
                ? "Сотрудники не видят, во сколько выходят коллеги. Руководители видят время всегда."
                : "Сотрудники видят время начала и конца смен коллег."}
            </span>
          </span>
          <Switch checked={cfg.hide_colleague_times} onCheckedChange={(v) => set({ hide_colleague_times: v })} />
        </label>
        <label className="flex cursor-pointer items-start gap-4">
          <span className="flex-1">
            <span className="block font-medium">Скрывать рабочие точки</span>
            <span className="block text-sm text-muted-foreground">
              {cfg.hide_colleague_locations
                ? "Сотрудники не видят, на какой точке работают коллеги, и занятость точек. Руководители видят точки всегда."
                : "Сотрудники видят точки коллег и занятость мест."}
            </span>
          </span>
          <Switch checked={cfg.hide_colleague_locations} onCheckedChange={(v) => set({ hide_colleague_locations: v })} />
        </label>
      </section>
      {/* 19.11: the point of a shift is the manager's to assign — «Смены → Распределение по точкам» */}
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <label className="flex cursor-pointer items-start gap-4">
          <span className="flex-1">
            <span className="block font-medium">Запретить самостоятельно выбирать точку</span>
            <span className="block text-sm text-muted-foreground">
              {cfg.shift_point_locked
                ? "Сотрудник записывается на день без точки и видит: «Выбор точки недоступен: точку назначит ваш тренер/инструктор». Точку назначает тренер или инструктор в «Смены → Распределение по точкам» и может отправить график кнопкой."
                : "Сейчас сотрудник сам выбирает точку при записи на смену. С запретом он записывается без точки, а точку назначает тренер или инструктор в «Смены → Распределение по точкам»."}
              {" "}На руководителей и админку не действует.
            </span>
          </span>
          <Switch checked={cfg.shift_point_locked} onCheckedChange={(v) => set({ shift_point_locked: v })} />
        </label>
      </section>
      {/* 11.12: while this is on the system rates the points; the manager's own ratings wait in «Точки» */}
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <label className="flex cursor-pointer items-start gap-4">
          <span className="flex-1">
            <span className="block font-medium">Автоматическая оценка точек</span>
            <span className="block text-sm text-muted-foreground">
              {cfg.points_auto_rating
                ? "Оценку точкам по дням недели ставит система по последним 90 дням: план на 90 % и выше — «хорошая», от 70 % — «средняя», ниже — «плохая»; меньше трёх выходов за день недели — мало данных. Ваши оценки сохранены и вернутся, когда выключите тумблер."
                : "Оценки точкам по дням недели ставите вы в «Точки» — статистика подсказывает. С тумблером их ставит система сама, а ваши ждут."}
            </span>
          </span>
          <Switch checked={cfg.points_auto_rating} onCheckedChange={(v) => set({ points_auto_rating: v })} />
        </label>
      </section>
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div className="flex items-start gap-4">
          <span className="flex-1">
            <span className="block font-medium">Архив целей и событий</span>
            <span className="block text-sm text-muted-foreground">
              {cfg.feed_hide_after_days
                ? `Завершённые уходят из ленты в «Архив» через ${cfg.feed_hide_after_days} ${plural(cfg.feed_hide_after_days, "день", "дня", "дней")} после окончания.`
                : "Завершённые уходят в «Архив» сразу после окончания."}
              {" "}Скрыть или вернуть вручную — глазом в «Целях» и «Событиях».
            </span>
          </span>
          <select aria-label="Через сколько дней в архив" className="h-10 rounded-xl border-0 bg-muted px-3 outline-none"
                  value={cfg.feed_hide_after_days} onChange={(e) => set({ feed_hide_after_days: Number(e.target.value) })}>
            {[0, 1, 2, 3, 5, 7, 14, 30].map((d) => <option key={d} value={d}>{d === 0 ? "сразу" : `${d} дн.`}</option>)}
          </select>
        </div>
      </section>
      <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div>
          <span className="block font-medium">Стажировка и второй этап</span>
          <span className="block text-sm text-muted-foreground">
            Сколько единиц к оплате нужно для проверки. Стажировка — учебные смены, они не оплачиваются; второй этап — рабочие
            смены после стажировки. Засчитывается то количество, которое администратор подтвердил в отчётах.
          </span>
        </div>
        <div className="grid grid-cols-2 gap-3">
          {([["internship_units", "Стажировка, ед."], ["second_stage_units", "Второй этап, ед."], ["training_cancel_limit", "Предупреждать после отмен обучения"]] as const).map(([k, label]) => (
            <label key={k} className="space-y-1">
              <span className="text-xs text-muted-foreground">{label}</span>
              <input inputMode="numeric" aria-label={label} className="h-11 w-full rounded-xl border-0 bg-muted px-3 text-[15px] tabular outline-none focus:ring-2 focus:ring-ring/25"
                     value={cfg[k] || ""} onChange={(e) => set({ [k]: Number(e.target.value.replace(/\D/g, "").slice(0, 5)) || 0 } as Partial<ScheduleSettings>)} />
            </label>
          ))}
        </div>
      </section>
      <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div>
          <span className="block font-medium">Группы «Предзакреп» и «Основная команда»</span>
          <span className="block text-sm text-muted-foreground">
            С какого подтверждённого рабочего дня — в основную команду; сверка членства раз в день; автоматические личные приглашения
            (каждому — один раз на группу).
          </span>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <label className="space-y-1">
            <span className="text-xs text-muted-foreground">Основная команда с, дней</span>
            <input inputMode="numeric" aria-label="Основная команда с, дней" value={cfg.main_team_days || ""}
                   onChange={(e) => set({ main_team_days: Number(e.target.value.replace(/\D/g, "").slice(0, 3)) || 0 })}
                   className="h-11 w-full rounded-xl border-0 bg-muted px-3 text-[15px] tabular outline-none focus:ring-2 focus:ring-ring/25" />
          </label>
          <label className="space-y-1">
            <span className="text-xs text-muted-foreground">Сверка в</span>
            <input type="time" aria-label="Сверка в" value={cfg.groups_check_time}
                   onChange={(e) => set({ groups_check_time: e.target.value })}
                   className="h-11 w-full rounded-xl border-0 bg-muted px-3 text-[15px] tabular outline-none focus:ring-2 focus:ring-ring/25" />
          </label>
        </div>
        <label className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1 text-sm">Приглашать автоматически</span>
          <Switch checked={cfg.groups_auto_invite} onCheckedChange={(v) => set({ groups_auto_invite: v })} />
        </label>
      </section>
      <section className="flex items-center justify-between gap-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <span className="min-w-0">
          <span className="block font-medium">Реферальные ссылки меняются</span>
          <span className="block text-sm text-muted-foreground">
            Старая ссылка и её QR-код перестают работать — у сотрудника в «Мои рефералы» таймер до смены.
          </span>
        </span>
        <select aria-label="Как часто меняются ссылки" className="h-10 rounded-xl border-0 bg-muted px-3 outline-none"
                value={cfg.link_ttl_minutes} onChange={(e) => set({ link_ttl_minutes: Number(e.target.value) })}>
          {[[30, "раз в 30 мин"], [60, "раз в час"], [180, "раз в 3 ч"], [720, "раз в 12 ч"], [1440, "раз в сутки"], [10080, "раз в неделю"]]
            .map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </section>
      <section className="flex items-center justify-between gap-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <span className="min-w-0">
          <span className="block font-medium">Аналитика: погрешность времени</span>
          <span className="block text-sm text-muted-foreground">
            Сколько часов вычитать из времени сдачи отчёта при расчёте производительности (ед/час) — на оформление и отправку.
            0 — погрешность выключена.
          </span>
        </span>
        <select aria-label="Погрешность, часов" className="h-10 shrink-0 rounded-xl border-0 bg-muted px-3 outline-none"
                value={cfg.analytics_tolerance_hours ?? 0} onChange={(e) => set({ analytics_tolerance_hours: Number(e.target.value) })}>
          {[0, 0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4].map((h) => <option key={h} value={h}>{h === 0 ? "выключена" : `${h} ч`}</option>)}
        </select>
      </section>
      <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!dirty || !!busy} onClick={save}>
        {busy && <LoaderCircle className="animate-spin" />} {dirty ? "Сохранить настройки" : "Всё сохранено"}
      </Button>
      {canRates && <RatesCard cfg={cfg} set={set} />}
      <ArchiveCard archive={data.archive} />
      <HeaderTitleCard />
      <GlobalLinkCard />
      <ReasonsCard />
      <TextsCard />
    </div>
  );
}

const ARCHIVE_TAGS = ["#нарушение", "#штраф", "#бонус", "#блок", "#пауза", "#роль", "#доступ", "#отчёт", "#выплата"];

function ArchiveCard({ archive }: { archive: SettingsResponse["archive"] }) {
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <div className="flex items-start gap-3">
        <span className={cn("grid size-10 shrink-0 place-items-center rounded-xl",
          archive.connected ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
          <Archive className="size-5" strokeWidth={1.8} />
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="font-semibold">Архивная группа</h2>
          <p className="text-sm text-muted-foreground">
            {archive.connected
              ? `Подключена: ${archive.title || "группа"}. Сюда уходят деньги, статусы и дисциплина.`
              : "Не подключена. События сохраняются в журнале и начнут уходить в группу после подключения."}
          </p>
        </div>
      </div>
      <div className="mt-4 flex flex-wrap gap-1.5">
        {ARCHIVE_TAGS.map((t) => (
          <span key={t} className="rounded-full bg-muted px-2.5 py-1 text-xs font-medium text-muted-foreground">{t}</span>
        ))}
      </div>
      {!archive.connected && (
        <ol className="mt-4 list-decimal space-y-1 pl-5 text-sm text-muted-foreground">
          <li>Создайте закрытую группу и добавьте в неё бота.</li>
          <li>Владелец отправляет в группе команду <code className="rounded bg-muted px-1.5 py-0.5 text-foreground">/archive_here</code>.</li>
          <li>Отключить — <code className="rounded bg-muted px-1.5 py-0.5 text-foreground">/archive_off</code> там же.</li>
        </ol>
      )}
    </section>
  );
}

type RateKey = "rate_base" | "rate_lazy" | "lazy_threshold" | "lazy_day_tolerance" | "trainer_commission" | "instructor_commission" | "piece_cap"
  | "revenue_per_piece" | "alice_rate" | "plus_rate";
const RATES: { key: RateKey; label: string; unit: string }[] = [
  { key: "rate_base", label: "Ставка", unit: "₽ за шт." },
  { key: "rate_lazy", label: "Налог на лень: ставка", unit: "₽ за шт." },
  { key: "lazy_threshold", label: "Налог на лень, если меньше", unit: "шт. за день" },
  { key: "lazy_day_tolerance", label: "Налог на лень: допуск выдачи команды", unit: "% недобора — в пределах нормы" },
  { key: "trainer_commission", label: "Тренеру с объёма сети", unit: "₽ за шт." },
  { key: "instructor_commission", label: "Инструктору с его людей", unit: "₽ за шт." },
  { key: "piece_cap", label: "Предел за штуку", unit: "₽ — ставка + тренер + инструктор" },
  { key: "revenue_per_piece", label: "Доход бизнеса за штуку", unit: "₽ — для заработка владельца" },
  { key: "alice_rate", label: "«Яндекс Алиса» за выполнение", unit: "₽ — проведённые выплаты не меняются" },
  { key: "plus_rate", label: "«Яндекс Плюс» за выполнение", unit: "₽ — проведённые выплаты не меняются" },
];

/** Piece rates (ТЗ 11.1): used by cards, stats, Excel and as defaults in the payout wizard. */
function RatesCard({ cfg, set }: { cfg: ScheduleSettings; set: (p: Partial<ScheduleSettings>) => void }) {
  const [resetting, setResetting] = useState(false);
  const { busy, run } = useAction();
  const productsOn = useProductsEnabled();  // 18.11: the products are off — their rates are hidden
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <h2 className="font-semibold">Ставки</h2>
      <p className="text-sm text-muted-foreground">Сохраняются кнопкой выше. В мастере выплаты их можно изменить для одной выплаты.</p>
      <div className="mt-4 grid grid-cols-2 gap-3">
        {RATES.filter((r) => productsOn || (r.key !== "alice_rate" && r.key !== "plus_rate")).map((r) => {
          // 10.12: a short unit stands beside the field on one line, a long explanation goes under it — before,
          // «₽ за шт.» was broken into «₽ за / шт.» by the narrow column
          const beside = r.unit.length <= 8;
          return (
            <label key={r.key} className="space-y-1.5">
              <span className="block text-xs text-muted-foreground">{r.label}</span>
              <span className="flex items-center gap-2">
                <input inputMode="numeric" className="h-11 w-24 rounded-xl border-0 bg-muted px-3 tabular outline-none focus:ring-2 focus:ring-ring/25"
                       value={String(cfg[r.key])}
                       onChange={(e) => set({ [r.key]: Math.min(r.key === "lazy_day_tolerance" ? 100 : 100000, Number(e.target.value.replace(/\D/g, "") || 0)) } as Partial<ScheduleSettings>)} />
                {beside && <span className="whitespace-nowrap text-sm text-muted-foreground">{r.unit}</span>}
              </span>
              {!beside && <span className="block text-xs leading-snug text-muted-foreground">{r.unit}</span>}
            </label>
          );
        })}
      </div>
      <p className={cn("mt-3 text-xs", Math.max(0, cfg.piece_cap - cfg.rate_base) === 0 ? "font-semibold text-cancel" : "text-muted-foreground")}>
        Дельта тренеру/инструктору: {Math.max(0, cfg.piece_cap - cfg.rate_base)} ₽ за штуку = предел {cfg.piece_cap} − ставка {cfg.rate_base}.
        {Math.max(0, cfg.piece_cap - cfg.rate_base) === 0 &&
          " Тренерских не будет: «Предел за штуку» должен быть больше ставки (например, 150 ₽ при ставке 120 ₽ — дельта 30 ₽)."}
      </p>
      {/* 18.11: a threshold change must not rewrite the past — wipe the pools and count from today on */}
      <Button variant="ghost" size="sm" className="press mt-4 h-9 rounded-xl px-3 text-wait hover:bg-wait-soft hover:text-wait"
              disabled={!!busy} onClick={() => setResetting(true)}>
        {busy === "lazy-reset" ? <LoaderCircle className="animate-spin" /> : <RotateCcw />} Сбросить копилки налога на лень всем
      </Button>
      <AlertDialog open={resetting} onOpenChange={setResetting}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Сбросить копилки всем?</AlertDialogTitle>
            <AlertDialogDescription>
              Накопленные штуки налога на лень обнулятся у всех, считать будет с сегодняшнего дня по текущему порогу.
              Нужно после смены порога, чтобы прошлое не пересчитывалось. Действие необратимо.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl"
                               onClick={async (e) => {
                                 e.preventDefault();
                                 try {
                                   if (await run("lazy-reset", (k) => api.admin.resetLazyPool(k), "Копилки обнулены — считаем с сегодняшнего дня")) {
                                     setResetting(false);
                                   }
                                 } catch { /* toast shown */ }
                               }}>
              Сбросить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
