"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { Archive, ChevronRight, LoaderCircle, Plus, RotateCcw, Search, X } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { api, type ScheduleSettings, type SettingsResponse } from "@/lib/api";
import { WEEKDAYS, plural } from "@/lib/format";
import { useCan, useProductsEnabled } from "@/lib/caps";
import { useAction, useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import {
  AUDIENCES, DEFAULT_OPEN, GROUPS, ROWS, findSettings, type GroupId, type Hit, type Row,
} from "@/lib/settings-groups";
import { GlobalLinkCard, HeaderTitleCard, ReasonsCard, TextsCard } from "./templates-section";
import {
  A, Block, EXTRA_KEY, Extra, FIELD, FlashContext, NavButton, NumberUnit, OPEN_KEY, Rows, SelectField,
  SettingsGroup, SettingsSearch, SettingsSubcard, TimeField, Toggle, useStoredList,
} from "./settings-ui";

// 25.12: the fund's settings come from the fund's own lazy piece — the panel's chunk does not carry them for everybody
const FundSettingsBlock = dynamic(() => import("./fund/fund-settings-block").then((m) => m.FundSettingsBlock),
  { loading: () => <Skeleton className="h-64 rounded-3xl" /> });

/** «Настройки» руководителя (ТЗ финансовой системы, §18): folding groups by theme and a search line. Everything that
 * is saved as a whole — switches, times, rates — is saved by one «Сохранить»: it appears at the bottom of the screen
 * as soon as something is changed; the cards that save by themselves are the exception. What is open is the person's
 * choice and is kept between visits; a group with unsaved changes says so even when it is folded. */
export function SettingsSection({ onOpenFund, onNavigate, roleTitle }: {
  onOpenFund?: () => void;
  /** 19.12 (ТЗ редизайна): быстрые переходы в смежные разделы из описаний настроек; 25.12 — any section id
   * (the old ones too) and the tab to open, as the panel's own `go` takes them */
  onNavigate?: (section: string, tab?: string | null) => void;
  /** реальная роль зрителя для предпросмотра шапки (не захардкоженный «Администратор») */
  roleTitle?: string;
}) {
  const canRates = useCan("money"); // rates are money: owners only
  // no refresh on opening the section again: the unsaved switches are kept until «Сохранить»
  const { data, setData } = useLoad(() => api.admin.settings(), [], false);
  const [cfg, setCfg] = useState<ScheduleSettings | null>(null);
  const { busy, run } = useAction();
  const [confirmUndo, setConfirmUndo] = useState(false);
  useEffect(() => {
    if (data) setCfg(data.settings);
  }, [data]);

  const groups = useMemo(() => GROUPS.filter((g) => canRates || !g.owner), [canRates]);
  const known = useMemo(() => groups.map((g) => g.id), [groups]);
  const [open, setOpen] = useStoredList(OPEN_KEY, known, DEFAULT_OPEN);
  const [extra, setExtra] = useStoredList(EXTRA_KEY, known, []);
  const [query, setQuery] = useState("");
  const [textsQuery, setTextsQuery] = useState("");
  const [flash, setFlash] = useState<string | null>(null);

  const changed = useMemo(() => {
    const keys = new Set<string>();
    if (cfg && data) {
      for (const k of Object.keys(cfg) as (keyof ScheduleSettings)[]) {
        if (JSON.stringify(cfg[k]) !== JSON.stringify(data.settings[k])) keys.add(k);
      }
    }
    return keys;
  }, [cfg, data]);
  const hits = useMemo(() => findSettings(query, !!canRates).slice(0, 12), [query, canRates]);

  useEffect(() => {
    if (!flash) return;
    const t = setTimeout(() => setFlash(null), 3000);
    return () => clearTimeout(t);
  }, [flash]);

  function pick(h: Hit) {
    setOpen((list) => (list.includes(h.group) ? list : [...list, h.group]));
    if (h.extra) setExtra((list) => (list.includes(h.group) ? list : [...list, h.group]));
    setQuery("");
    // the row comes together with its group — look for it once the screen has drawn it; a row that shows only
    // while its main switch is on is replaced by that switch
    requestAnimationFrame(() => requestAnimationFrame(() => {
      const el = document.getElementById(`setting-${h.anchor}`) ?? (h.parent ? document.getElementById(`setting-${h.parent}`) : null);
      if (!el) return;
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      setFlash(el.id.slice("setting-".length));
    }));
  }

  if (!cfg || !data) return <Skeleton className="h-96 rounded-3xl" />;
  const set = (patch: Partial<ScheduleSettings>) => setCfg({ ...cfg, ...patch });

  async function save() {
    try {
      // only the changed keys: GET returns finance_* to the owner, and PATCH rejects any request
      // carrying them (422 finance_settings_elsewhere) — echoing the whole object broke every save
      const body = Object.fromEntries([...changed].map((k) => [k, cfg![k as keyof ScheduleSettings]])) as Partial<ScheduleSettings>;
      const res = await run("save", () => api.admin.saveSettings(body), "Настройки сохранены");
      // the saved state becomes the reference too: «dirty» is counted against it. Earlier the reference stayed
      // the one loaded on open — the button did not go out after saving and «Всё сохранено» lied on a toggle back
      if (res) {
        setCfg(res.settings);
        setData((d) => (d ? { ...d, settings: res.settings } : d));
        // 19.12: the theme and the snow repaint the app right after saving — MiniApp listens and patches `me`,
        // so the owner sees the result without reopening the app
        const applied: Partial<Pick<ScheduleSettings, "festive_theme" | "snow_enabled">> = {};
        if ("festive_theme" in body) applied.festive_theme = !!res.settings.festive_theme;
        if ("snow_enabled" in body) applied.snow_enabled = !!res.settings.snow_enabled;
        if (Object.keys(applied).length) {
          window.dispatchEvent(new CustomEvent("vykhod:settings-applied", { detail: applied }));
        }
      }
    } catch {
      /* toast shown */
    }
  }

  const isOpen = (id: GroupId) => open.includes(id);
  const toggle = (id: GroupId) => setOpen((list) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]));
  const isExtra = (id: GroupId) => extra.includes(id);
  const toggleExtra = (id: GroupId) => setExtra((list) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]));
  const touched = (id: GroupId) => (GROUPS.find((g) => g.id === id)?.keys ?? []).some((k) => changed.has(k));
  const changedGroups = groups.filter((g) => touched(g.id)).map((g) => g.title);
  const dirty = changed.size > 0;

  /** An automatic message (19.12, ТЗ редизайна): the switch, and under it — while it is on — a nested plate
   * with an even two-column grid of named parameters; time is always 24 h, no dangling commas. */
  const message = (r: Row) => {
    const on = cfg[r.enabled] as boolean;
    const cell = "min-w-0 space-y-1";
    const label = "block text-xs text-muted-foreground";
    return (
      <li key={r.enabled} className="space-y-3 py-3.5 first:pt-0 last:pb-0">
        <A k={r.enabled}>
          <label className="flex cursor-pointer items-start gap-4">
            <span className="flex-1">
              <span className="block font-medium">{r.title}</span>
              <span className="block text-sm text-muted-foreground">{r.text}</span>
            </span>
            <Switch checked={on} onCheckedChange={(v) => set({ [r.enabled]: v,
              ...(r.days && v && !cfg[r.days] ? { [r.days]: 3 } : {}) } as Partial<ScheduleSettings>)} />
          </label>
        </A>
        {on && (
          <div className="grid grid-cols-2 gap-3 rounded-2xl bg-muted/40 p-3.5">
            {r.weekday && (
              <label className={cell}>
                <span className={label}>День недели</span>
                <SelectField ariaLabel="День недели" value={cfg[r.weekday] as number}
                             onChange={(v) => set({ [r.weekday!]: Number(v) } as Partial<ScheduleSettings>)}>
                  {WEEKDAYS.map((w, i) => <option key={w} value={i}>{w}</option>)}
                </SelectField>
              </label>
            )}
            {r.days && (
              <label className={cell}>
                <span className={label}>Минимум в неделю</span>
                <SelectField ariaLabel="Минимум дней в неделю" value={(cfg[r.days] as number) || 3}
                             onChange={(v) => set({ [r.days!]: Number(v) } as Partial<ScheduleSettings>)}>
                  {[1, 2, 3, 4, 5, 6, 7].map((n) => <option key={n} value={n}>{n} {plural(n, "день", "дня", "дней")}</option>)}
                </SelectField>
              </label>
            )}
            {r.time && (
              <label className={cell}>
                <span className={label}>{r.deadline ? "Напомнить в (МСК)" : "Время (МСК)"}</span>
                <TimeField ariaLabel="Время (МСК)" value={cfg[r.time] as string}
                           onChange={(v) => set({ [r.time!]: v } as Partial<ScheduleSettings>)} />
              </label>
            )}
            {r.deadline && (
              <label className={cell}>
                <span className={label}>Срок до (МСК)</span>
                <TimeField ariaLabel="Срок до (МСК)" value={cfg[r.deadline] as string}
                           onChange={(v) => set({ [r.deadline!]: v } as Partial<ScheduleSettings>)} />
              </label>
            )}
            {r.delay && (
              <label className={cn(cell, "col-span-2")}>
                <span className={label}>Через сколько минут после конца смены</span>
                <NumberUnit ariaLabel="Через минут после конца смены" max={240} unit="мин" value={cfg[r.delay] as number}
                            onChange={(v) => set({ [r.delay!]: v } as Partial<ScheduleSettings>)} />
              </label>
            )}
            {r.lead && (
              <label className={cell}>
                <span className={label}>За сколько до срока сдачи</span>
                <SelectField ariaLabel="За сколько до срока сдачи" value={cfg[r.lead] as number}
                             onChange={(v) => set({ [r.lead!]: Number(v) } as Partial<ScheduleSettings>)}>
                  {[30, 60, 120, 180, 240, 360].map((m) => <option key={m} value={m}>{m < 60 ? `${m} мин` : `${m / 60} ч`}</option>)}
                </SelectField>
              </label>
            )}
            {r.audience && (
              <label className={cell}>
                <span className={label}>Получатели</span>
                <SelectField ariaLabel="Получатели" value={cfg[r.audience] as string}
                             onChange={(v) => set({ [r.audience!]: v } as Partial<ScheduleSettings>)}>
                  {AUDIENCES.map((a) => <option key={a.value} value={a.value}>{a.label}</option>)}
                </SelectField>
              </label>
            )}
            {r.fixedDay && <span className="col-span-2 text-xs text-muted-foreground">Уходит {r.fixedDay}.</span>}
          </div>
        )}
      </li>
    );
  };

  const main = ROWS.filter((r) => !r.extra);
  const rare = ROWS.filter((r) => r.extra);
  const days = cfg.team_limit_days ?? [null, null, null, null, null, null, null];

  return (
    <FlashContext.Provider value={flash}>
      {/* 19.12 (ТЗ редизайна): pb при несохранённом — липкая панель не накрывает нижние кнопки */}
      <div className={cn("space-y-4", dirty && "pb-8")}>
        <SettingsSearch hits={hits} query={query} onQuery={setQuery} onPick={pick} />
        <p className="px-1 text-sm text-muted-foreground">
          Настройки собраны по темам. Поменяли переключатель — внизу экрана появится «Сохранить».
        </p>

        <SettingsGroup id="app" open={isOpen("app")} onToggle={() => toggle("app")} changed={touched("app")}
                       title="Приложение" hint="Надпись и кнопка в шапке, новогодняя тема и снег, архив ленты">
          {/* 19.12 (ТЗ редизайна): три раздельных блока; карточки с автосохранением помечены явно */}
          <A k="header-title"><SettingsSubcard badge><HeaderTitleCard bare roleTitle={roleTitle} /></SettingsSubcard></A>
          <A k="global-link"><SettingsSubcard badge><GlobalLinkCard bare /></SettingsSubcard></A>
          <Block title="Оформление и лента">
            <Toggle k="festive_theme" label="Новогодняя тема" checked={!!cfg.festive_theme}
                    text="Праздничное оформление во всех разделах у всей команды: новогодние цвета, гирлянда и нарядные тёмные карточки. Применяется сразу после сохранения; после праздников выключите."
                    onChange={(v) => set({ festive_theme: v })} />
            <Toggle k="snow_enabled" label="Снег поверх экранов" checked={!!cfg.snow_enabled}
                    text="Мягкий снег поверх экранов приложения у всех — отдельный тумблер, не зависит от новогодней темы. При системном «уменьшить движение» снега нет."
                    onChange={(v) => set({ snow_enabled: v })} />
            <Extra open={isExtra("app")} onToggle={() => toggleExtra("app")}>
              <A k="feed_hide_after_days">
                <div className="space-y-3">
                  <span className="block font-medium">Архив целей и событий</span>
                  <span className="block text-sm text-muted-foreground">
                    {cfg.feed_hide_after_days
                      ? `Завершённые уходят из ленты в «Архив» через ${cfg.feed_hide_after_days} ${plural(cfg.feed_hide_after_days, "день", "дня", "дней")} после окончания.`
                      : "Завершённые уходят в «Архив» сразу после окончания."}
                    {" "}Скрыть или вернуть вручную — глазом в «Целях» и «Событиях».
                  </span>
                  <SelectField ariaLabel="Через сколько дней в архив" value={cfg.feed_hide_after_days}
                               onChange={(v) => set({ feed_hide_after_days: Number(v) })}>
                    {[0, 1, 2, 3, 5, 7, 14, 30].map((d) => <option key={d} value={d}>{d === 0 ? "сразу" : `${d} дн.`}</option>)}
                  </SelectField>
                </div>
              </A>
            </Extra>
          </Block>
        </SettingsGroup>

        <SettingsGroup id="notify" open={isOpen("notify")} onToggle={() => toggle("notify")} changed={touched("notify")}
                       title="Уведомления и напоминания" hint="Что и когда бот пишет сотрудникам и руководителям">
          <Block title="Автоматические сообщения">
            <p className="text-sm text-muted-foreground">Время московское. Каждое сообщение уходит один раз в день.</p>
            <ul className="divide-y divide-border/60">{main.map(message)}</ul>
          </Block>
          <Block title="Служебные уведомления">
            <p className="text-sm text-muted-foreground">
              «Встал в график», «взял выходной», заявки на изменение профиля и другие служебные — руководителям и
              тренерам. Карточки, где нужно решение (срочная заявка, финальная отмена, штраф, заявка на регистрацию),
              всегда приходят сразу.
            </p>
            <Toggle k="staff_digest_enabled" label="Группировать в сводку" checked={cfg.staff_digest_enabled}
                    onChange={(v) => set({ staff_digest_enabled: v })} />
            {cfg.staff_digest_enabled && (
              <label className="block space-y-1">
                <span className="block text-xs text-muted-foreground">Сводка не чаще, чем</span>
                <SelectField ariaLabel="Как часто присылать сводку" value={cfg.staff_digest_every_min}
                             onChange={(v) => set({ staff_digest_every_min: Number(v) })}>
                  {[[15, "раз в 15 мин"], [30, "раз в 30 мин"], [60, "раз в час"], [120, "раз в 2 часа"],
                    [180, "раз в 3 часа"], [360, "раз в 6 часов"], [720, "раз в 12 часов"], [1440, "раз в сутки"]]
                    .map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </SelectField>
              </label>
            )}
            <Toggle k="staff_digest_silent" label="Без звука" checked={cfg.staff_digest_silent}
                    text="Служебные уведомления приходят без звука и вибрации." onChange={(v) => set({ staff_digest_silent: v })} />
            <Toggle k="staff_digest_quiet" label="Тихие часы" checked={cfg.staff_digest_quiet}
                    text="Ночью сводка только копится — всё придёт одним сообщением утром." onChange={(v) => set({ staff_digest_quiet: v })} />
            {cfg.staff_digest_quiet && (
              <div className="grid grid-cols-2 gap-3 rounded-2xl bg-muted/40 p-3.5">
                <label className="min-w-0 space-y-1">
                  <span className="block text-xs text-muted-foreground">Начало (МСК)</span>
                  <TimeField ariaLabel="Начало тихих часов" value={cfg.staff_digest_quiet_from}
                             onChange={(v) => set({ staff_digest_quiet_from: v })} />
                </label>
                <label className="min-w-0 space-y-1">
                  <span className="block text-xs text-muted-foreground">Конец (МСК)</span>
                  <TimeField ariaLabel="Конец тихих часов" value={cfg.staff_digest_quiet_to}
                             onChange={(v) => set({ staff_digest_quiet_to: v })} />
                </label>
              </div>
            )}
          </Block>
          <Extra open={isExtra("notify")} onToggle={() => toggleExtra("notify")}>
            <ul className="divide-y divide-border/60">{rare.map(message)}</ul>
            <A k="archive"><SettingsSubcard title="Архивная группа"><ArchiveCard archive={data.archive} /></SettingsSubcard></A>
          </Extra>
        </SettingsGroup>

        <SettingsGroup id="work" open={isOpen("work")} onToggle={() => toggle("work")} changed={touched("work")}
                       title="График и работа" hint="Что видят сотрудники в «Графике», точки">
          <Block title="Коллеги в «Графике»">
            <Rows>
              <Toggle k="show_colleague_names" label="Имена коллег в графике" checked={cfg.show_colleague_names}
                      text={cfg.show_colleague_names
                        ? "Сотрудники видят, кто ещё выходит в их день."
                        : "Сотрудники видят только, сколько человек выходит. Руководители видят имена всегда."}
                      onChange={(v) => set({ show_colleague_names: v })} />
              {/* 08.12: two more independent toggles — colleagues' times and points */}
              <Toggle k="hide_colleague_times" label="Скрывать время начала работы" checked={cfg.hide_colleague_times}
                      text={cfg.hide_colleague_times
                        ? "Сотрудники не видят, во сколько выходят коллеги. Руководители видят время всегда."
                        : "Сотрудники видят время начала и конца смен коллег."}
                      onChange={(v) => set({ hide_colleague_times: v })} />
              <Toggle k="hide_colleague_locations" label="Скрывать рабочие точки" checked={cfg.hide_colleague_locations}
                      text={cfg.hide_colleague_locations
                        ? "Сотрудники не видят, на какой точке работают коллеги, и занятость точек. Руководители видят точки всегда."
                        : "Сотрудники видят точки коллег и занятость мест."}
                      onChange={(v) => set({ hide_colleague_locations: v })} />
            </Rows>
          </Block>
          {/* 19.12 (ТЗ редизайна): тумблеры точек — отдельным подблоком с переходом в «Точки» */}
          <Block title="Точки и аналитика">
            <Rows>
              {/* 19.11: the point of a shift is the manager's to assign — «Смены → Распределение по точкам» */}
              <Toggle k="shift_point_locked" label="Запретить самостоятельно выбирать точку" checked={cfg.shift_point_locked}
                      text={<>
                        {cfg.shift_point_locked
                          ? "Сотрудник записывается на день без точки и видит: «Выбор точки недоступен: точку назначит ваш тренер/инструктор». Точку назначает тренер или инструктор в «Смены → Распределение по точкам» и может отправить график кнопкой."
                          : "Сейчас сотрудник сам выбирает точку при записи на смену. С запретом он записывается без точки, а точку назначает тренер или инструктор в «Смены → Распределение по точкам»."}
                        {" "}На руководителей и админку не действует.
                      </>}
                      onChange={(v) => set({ shift_point_locked: v })} />
              {/* 11.12: while this is on the system rates the points; the manager's own ratings wait in «Точки» */}
              <Toggle k="points_auto_rating" label="Автоматическая оценка точек" checked={cfg.points_auto_rating}
                      text={cfg.points_auto_rating
                        ? "Оценку точкам по дням недели ставит система по последним 90 дням: план на 90 % и выше — «хорошая», от 70 % — «средняя», ниже — «плохая»; меньше трёх выходов за день недели — мало данных. Ваши оценки сохранены и вернутся, когда выключите тумблер."
                        : "Оценки точкам по дням недели ставите вы в «Точки» — статистика подсказывает. С тумблером их ставит система сама, а ваши ждут."}
                      onChange={(v) => set({ points_auto_rating: v })} />
            </Rows>
            <NavButton label="Открыть «Точки» в «Распределении»" onClick={onNavigate && (() => onNavigate("assign", "catalog"))} />
          </Block>
          {/* 25.12 (ТЗ «Пешеходы» №2): нормативы слоя «Эффективность» — расчёт и рекомендации, статусы LADDER не меняет */}
          <Block title="Эффективность">
            <p className="text-sm text-muted-foreground">
              Вкладка «Эффективность» в «Аналитике»: балльная оценка людей, команд и точек. Личная цель считается
              с поправкой на выданный команде объём — за невыданное оценка не наказывает. Оценка только считает
              и рекомендует: статусы LADDER и деньги она не меняет.
            </p>
            <div className="space-y-4">
              <A k="eff_norm_uph">
                <label className="block space-y-1.5">
                  <span className="block text-xs text-muted-foreground">Норма единиц/час на человека</span>
                  <NumberUnit ariaLabel="Норма единиц в час на человека" unit="шт/ч" max={1000}
                              value={cfg.eff_norm_uph} onChange={(v) => set({ eff_norm_uph: Math.max(0, v) })} />
                </label>
              </A>
              <div className="grid grid-cols-2 gap-3">
                <A k="eff_low_pct">
                  <label className="block space-y-1.5">
                    <span className="block text-xs text-muted-foreground">Ниже нормы, % цели</span>
                    <NumberUnit ariaLabel="Граница «ниже нормы», процентов" unit="%" max={1000}
                                value={cfg.eff_low_pct} onChange={(v) => set({ eff_low_pct: Math.max(0, v) })} />
                  </label>
                </A>
                <A k="eff_high_pct">
                  <label className="block space-y-1.5">
                    <span className="block text-xs text-muted-foreground">Выше нормы, % цели</span>
                    <NumberUnit ariaLabel="Граница «выше нормы», процентов" unit="%" max={1000}
                                value={cfg.eff_high_pct} onChange={(v) => set({ eff_high_pct: Math.max(0, v) })} />
                  </label>
                </A>
              </div>
              <A k="eff_weight_fulfillment">
                <div className="space-y-1.5">
                  <span className="block text-xs text-muted-foreground">Веса балльной оценки (сумма — ровно 100)</span>
                  <div className="grid grid-cols-3 gap-2">
                    <NumberUnit ariaLabel="Вес выполнения, процентов" unit="% вып." max={100}
                                value={cfg.eff_weight_fulfillment}
                                onChange={(v) => set({ eff_weight_fulfillment: Math.max(0, Math.min(100, v)) })} />
                    <NumberUnit ariaLabel="Вес ед/час, процентов" unit="% скор." max={100}
                                value={cfg.eff_weight_uph}
                                onChange={(v) => set({ eff_weight_uph: Math.max(0, Math.min(100, v)) })} />
                    <NumberUnit ariaLabel="Вес качества, процентов" unit="% кач." max={100}
                                value={cfg.eff_weight_quality}
                                onChange={(v) => set({ eff_weight_quality: Math.max(0, Math.min(100, v)) })} />
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Сейчас: {(cfg.eff_weight_fulfillment ?? 0) + (cfg.eff_weight_uph ?? 0) + (cfg.eff_weight_quality ?? 0)} из 100.
                    Сохранить не получится, пока сумма не сойдётся.
                  </p>
                </div>
              </A>
            </div>
          </Block>
          {/* 25.12 (ТЗ «Пешеходы» №10): напоминания о промежуточных и итоговом скриншотах — служебные
              уведомления владельцам, тренерам и инструкторам людей смены; уважают «Группировать в сводку» */}
          <Block title="Замеры работы">
            <Rows>
              <div className="space-y-1.5">
                <span className="block font-medium">Промежуточные скриншоты</span>
                <span className="block text-sm text-muted-foreground">
                  Каждые N часов от начала смены руководителям: «Промежуточный скриншот: имя, смена с 14:00».
                  Одно напоминание на человека на интервал. 0 — выключены.
                </span>
                <SelectField ariaLabel="Напоминать каждые, часов" value={cfg.workcheck_remind_every_hours ?? 0}
                             onChange={(v) => set({ workcheck_remind_every_hours: Number(v) })}>
                  {[0, 1, 1.5, 2, 3, 4, 6].map((h) => <option key={h} value={h}>{h === 0 ? "выключены" : `${h} ч`}</option>)}
                </SelectField>
              </div>
              <div className="space-y-1.5">
                <span className="block font-medium">Итоговый скриншот за день</span>
                <span className="block text-sm text-muted-foreground">
                  В это время руководителям людей, стоящих в смене: «Загрузите итоговый скриншот за день».
                </span>
                <SelectField ariaLabel="Время итогового скриншота" value={cfg.workcheck_final_time || ""}
                             onChange={(v) => set({ workcheck_final_time: v })}>
                  {["", "18:00", "19:00", "20:00", "21:00", "21:30", "22:00"].map((t) =>
                    <option key={t} value={t}>{t === "" ? "выключен" : t}</option>)}
                </SelectField>
              </div>
            </Rows>
          </Block>
          <Extra open={isExtra("work")} onToggle={() => toggleExtra("work")}>
            <A k="analytics_tolerance_hours">
              <div className="space-y-3">
                <span className="block font-medium">Аналитика: погрешность времени</span>
                <span className="block text-sm text-muted-foreground">
                  Сколько часов вычитать из времени сдачи отчёта при расчёте производительности (ед/час) — на оформление и отправку.
                  0 — погрешность выключена.
                </span>
                <SelectField ariaLabel="Погрешность, часов" value={cfg.analytics_tolerance_hours ?? 0}
                             onChange={(v) => set({ analytics_tolerance_hours: Number(v) })}>
                  {[0, 0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4].map((h) => <option key={h} value={h}>{h === 0 ? "выключена" : `${h} ч`}</option>)}
                </SelectField>
              </div>
            </A>
          </Extra>
        </SettingsGroup>

        {/* 01.12: team daily volume limits — the whole team's ceiling per day, exceptions via «Смены → Лимиты» */}
        <SettingsGroup id="limits" open={isOpen("limits")} onToggle={() => toggle("limits")} changed={touched("limits")}
                       title="Лимиты и карьера" hint="Потолок объёма на день, LADDER и LP">
          <Block title="Командные лимиты объёма">
            <p className="text-sm text-muted-foreground">
              Максимум штук на день для всей команды в «Графике». Недельный лимит — сумма дневных, считается сам.
              При нуле свободного объёма обычная запись закрывается, сотрудник может запросить индивидуальное
              разрешение («Смены → Лимиты»). Если снизить лимит ниже уже набранного — записи не трогаются,
              превышение видно в «Графике».
            </p>
            <div className="space-y-4">
              <div className="space-y-4">
                <Toggle k="team_limits_enabled" label="Включить лимиты" checked={cfg.team_limits_enabled}
                        onChange={(v) => set({ team_limits_enabled: v })} />
                {cfg.team_limits_enabled && (
                  <>
                    <label className="block space-y-1">
                      <span className="block text-xs text-muted-foreground">Лимит на день (общий)</span>
                      <NumberUnit ariaLabel="Лимит на день (общий)" unit="шт." value={cfg.team_daily_limit}
                                  onChange={(v) => set({ team_daily_limit: Math.max(1, v) })} />
                    </label>
                    <div className="space-y-1.5">
                      <span className="text-sm text-muted-foreground">Свои лимиты по дням недели (пусто — общий)</span>
                      <div className="grid grid-cols-7 gap-1.5">
                        {["пн", "вт", "ср", "чт", "пт", "сб", "вс"].map((w, i) => (
                          <label key={w} className="space-y-1 text-center text-xs text-muted-foreground">
                            {w}
                            <input inputMode="numeric" placeholder="—"
                                   className="h-11 w-full rounded-xl border-0 bg-muted text-center text-[15px] text-foreground tabular outline-none placeholder:text-muted-foreground/60 focus:ring-2 focus:ring-ring/25"
                                   value={days[i] == null ? "" : String(days[i])}
                                   onChange={(e) => {
                                     const raw = e.target.value.replace(/\D/g, "").slice(0, 6);
                                     const next = [...days];
                                     next[i] = raw ? Math.max(1, Number(raw)) : null;
                                     set({ team_limit_days: next.every((v) => v == null) ? null : next });
                                   }} />
                          </label>
                        ))}
                      </div>
                    </div>
                    <p className="text-sm text-muted-foreground">
                      Лимит на неделю: <b className="tabular text-foreground">
                        {(cfg.team_limit_days ?? Array.from({ length: 7 }, () => cfg.team_daily_limit))
                          .reduce((s: number, v) => s + (v ?? cfg.team_daily_limit), 0)} шт.
                      </b>
                    </p>
                    <Toggle k="team_limits_show_remaining" label="Показывать доступный объём сотрудникам" checked={cfg.team_limits_show_remaining}
                            text="Выкл — цифры остатка видят только владелец и админы; ограничения продолжают работать."
                            onChange={(v) => set({ team_limits_show_remaining: v })} />
                    {/* 25.12 (ТЗ «Пешеходы» №12): точка в заявке сверх лимита — по умолчанию выключена */}
                    <Toggle k="limit_request_point" label="Точка в заявке сверх лимита" checked={cfg.limit_request_point}
                            text="Вкл — сотрудник в заявке на дополнительный выход обязан выбрать точку."
                            onChange={(v) => set({ limit_request_point: v })} />
                  </>
                )}
              </div>
            </div>
          </Block>
          {/* 01.12 LADDER: the career system and the two independent leaderboard protections (docs/tz-ladder.md) */}
          <Block title="LADDER — статусы и LP">
            <p className="text-sm text-muted-foreground">
              Карьерные статусы BROKE…PRIME, баллы LP, рейтинг и достижения. Выключено по умолчанию.
              Управление — «Карьера → LADDER» и «LP», право «Управление LP» — в карточке «Команды».
            </p>
            <Rows>
              <Toggle k="ladder_enabled" label="Включить LADDER" checked={cfg.ladder_enabled}
                      onChange={(v) => set({ ladder_enabled: v })} />
              {cfg.ladder_enabled && (
                <>
                  <Toggle k="ladder_block_profiles" label="Запретить переход в профиль из рейтинга" checked={cfg.ladder_block_profiles}
                          text="ФИО, статус и LP видны, но открыть профиль нельзя." onChange={(v) => set({ ladder_block_profiles: v })} />
                  <Toggle k="ladder_hide_names" label="Скрыть ФИО в рейтинге" checked={cfg.ladder_hide_names}
                          text="Вместо имени — «Сотрудник №N». Оба переключателя независимы." onChange={(v) => set({ ladder_hide_names: v })} />
                  <Toggle k="ladder_group_tags" label="Статусные теги в Telegram-группах" checked={cfg.ladder_group_tags}
                          text="Боту нужно право «Управление тегами» (can_manage_tags) в каждой группе." onChange={(v) => set({ ladder_group_tags: v })} />
                </>
              )}
              {/* 16.12 (ТЗ заказчика): порог заявки на инструкторство — справка «Карьеры» и кнопка заявки */}
              <A k="ladder_instructor_from">
                <label className="block space-y-1">
                  <span className="block text-xs text-muted-foreground">Заявка на инструкторство со статуса</span>
                  <SelectField ariaLabel="Заявка на инструкторство со статуса" value={cfg.ladder_instructor_from}
                               onChange={(v) => set({ ladder_instructor_from: v as ScheduleSettings["ladder_instructor_from"] })}>
                    {(["BROKE", "GRINDER", "CHAMP", "HUSTLER", "PRIME"] as const).map((s) => <option key={s} value={s}>{s}</option>)}
                  </SelectField>
                </label>
              </A>
            </Rows>
            <div className="space-y-2">
              {/* 25.12: «Лимиты» — вкладка «Заявки» в «Дне», LADDER — в группе «Мотивация» */}
              <NavButton label="Открыть «День → Заявки»" onClick={onNavigate && (() => onNavigate("limits"))} />
              <NavButton label="Открыть «Мотивация → LADDER»" onClick={onNavigate && (() => onNavigate("ladder"))} />
            </div>
          </Block>
        </SettingsGroup>

        <SettingsGroup id="training" open={isOpen("training")} onToggle={() => toggle("training")} changed={touched("training")}
                       title="Обучение и группы" hint="Стажировка, второй этап, группы состава">
          <Block title="Стажировка и второй этап">
            <p className="text-sm text-muted-foreground">
              Сколько единиц к оплате нужно для проверки. Стажировка — учебные смены, они не оплачиваются; второй этап — рабочие
              смены после стажировки. Засчитывается то количество, которое администратор подтвердил в отчётах.
            </p>
            {/* 19.12 (ТЗ редизайна): два поля в две колонки, третье — полной строкой, без пустой половины */}
            <div className="grid grid-cols-2 gap-3">
              {([["internship_units", "Стажировка, ед."], ["second_stage_units", "Второй этап, ед."]] as const).map(([k, label]) => (
                <label key={k} className="space-y-1">
                  <span className="text-xs text-muted-foreground">{label}</span>
                  <input inputMode="numeric" aria-label={label} className={FIELD}
                         value={cfg[k] || ""} onChange={(e) => set({ [k]: Number(e.target.value.replace(/\D/g, "").slice(0, 5)) || 0 } as Partial<ScheduleSettings>)} />
                </label>
              ))}
            </div>
            <label className="flex items-center justify-between gap-3 rounded-2xl bg-muted/40 p-3.5">
              <span className="text-sm text-muted-foreground">Предупреждать после отмен обучения</span>
              <input inputMode="numeric" aria-label="Предупреждать после отмен обучения"
                     className="h-11 w-24 shrink-0 rounded-xl border-0 bg-muted px-3 text-center text-[15px] tabular outline-none focus:ring-2 focus:ring-ring/25"
                     value={cfg.training_cancel_limit || ""}
                     onChange={(e) => set({ training_cancel_limit: Number(e.target.value.replace(/\D/g, "").slice(0, 5)) || 0 })} />
            </label>
          </Block>
          {/* 18.12 (ТЗ онбординга §9): the time control of a candidate's answer */}
          <Block title="Срок ответа кандидата">
            <p className="text-sm text-muted-foreground">
              Кандидата, которого просят дополнить анкету или ответить на приглашение, без ответа через первое время ждёт
              напоминание, через второе — отметка «Просрочено» у руководителя. Ничего не закрывается и не решается само.
            </p>
            <div className="grid grid-cols-2 gap-3">
              {([["reply_reminder_hours", "Напоминание через, ч"], ["reply_overdue_hours", "Просрочено через, ч"]] as const).map(([k, label]) => (
                <label key={k} className="space-y-1">
                  <span className="text-xs text-muted-foreground">{label}</span>
                  <input inputMode="numeric" aria-label={label} className={FIELD}
                         value={cfg[k] || ""} onChange={(e) => set({ [k]: Number(e.target.value.replace(/\D/g, "").slice(0, 3)) || 0 } as Partial<ScheduleSettings>)} />
                </label>
              ))}
            </div>
          </Block>
          {/* 18.12 (ТЗ онбординга §7): the list the questionnaire's experience step offers — editable without touching the code */}
          <A k="experience_directions">
            <Block title="Опыт работы в анкете кандидата">
              <p className="text-sm text-muted-foreground">
                Направления работы с людьми, которые кандидат отмечает в анкете. Одно направление — одна строка. Список
                можно менять в любой момент: уже отправленные анкеты остаются как были.
              </p>
              <ul className="space-y-2">
                {(cfg.experience_directions ?? []).map((d, i, all) => (
                  <li key={i} className="flex items-center gap-2">
                    <input aria-label={`Направление ${i + 1}`} maxLength={40} value={d}
                           onChange={(e) => set({ experience_directions: all.map((x, n) => (n === i ? e.target.value : x)) })}
                           className="h-11 min-w-0 flex-1 rounded-xl border-0 bg-muted px-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
                    <button type="button" aria-label="Убрать направление" disabled={all.length <= 1}
                            onClick={() => set({ experience_directions: all.filter((_, n) => n !== i) })}
                            className="press grid size-11 shrink-0 place-items-center rounded-xl text-cancel hover:bg-cancel-soft disabled:opacity-40">
                      <X className="size-4" />
                    </button>
                  </li>
                ))}
              </ul>
              <Button variant="secondary" className="press h-11 w-full rounded-xl" disabled={(cfg.experience_directions ?? []).length >= 30}
                      onClick={() => set({ experience_directions: [...(cfg.experience_directions ?? []), ""] })}>
                <Plus /> Добавить направление
              </Button>
            </Block>
          </A>
          <Block title="Группы «Предзакреп» и «Основная команда»">
            <p className="text-sm text-muted-foreground">
              С какого подтверждённого рабочего дня — в основную команду; сверка членства раз в день; автоматические личные приглашения
              (каждому — один раз на группу).
            </p>
            <div className="grid grid-cols-2 gap-3">
              <label className="space-y-1">
                <span className="text-xs text-muted-foreground">В основную через, дн.</span>
                <input inputMode="numeric" aria-label="В основную через, дней" value={cfg.main_team_days || ""}
                       onChange={(e) => set({ main_team_days: Number(e.target.value.replace(/\D/g, "").slice(0, 3)) || 0 })}
                       className={FIELD} />
              </label>
              <label className="space-y-1">
                <span className="text-xs text-muted-foreground">Сверка в (МСК)</span>
                <TimeField ariaLabel="Сверка в (МСК)" value={cfg.groups_check_time}
                           onChange={(v) => set({ groups_check_time: v })} />
              </label>
            </div>
            <Toggle k="groups_auto_invite" label="Приглашать автоматически" checked={cfg.groups_auto_invite}
                    onChange={(v) => set({ groups_auto_invite: v })} />
          </Block>
        </SettingsGroup>

        <SettingsGroup id="referral" open={isOpen("referral")} onToggle={() => toggle("referral")} changed={touched("referral")}
                       title="Реферальная программа" hint="Как часто меняются ссылки">
          <A k="link_ttl_minutes">
            <div className="space-y-3">
              <span className="block font-medium">Реферальные ссылки меняются</span>
              <span className="block text-sm text-muted-foreground">
                Старая ссылка и её QR-код перестают работать — у сотрудника в «Мои рефералы» таймер до смены.
              </span>
              <SelectField ariaLabel="Как часто меняются ссылки" value={cfg.link_ttl_minutes}
                           onChange={(v) => set({ link_ttl_minutes: Number(v) })}>
                {[[30, "раз в 30 мин"], [60, "раз в час"], [180, "раз в 3 ч"], [720, "раз в 12 ч"], [1440, "раз в сутки"], [10080, "раз в неделю"]]
                  .map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </SelectField>
            </div>
          </A>
        </SettingsGroup>

        {canRates && (
          <SettingsGroup id="money" open={isOpen("money")} onToggle={() => toggle("money")} changed={touched("money")}
                         title="Ставки и расчёты" hint="За штуку, комиссии, налог на лень">
            <A k="rate_base"><RatesCard cfg={cfg} set={set} /></A>
            {/* 25.12 (ТЗ «Пешеходы» №15): сообщение сотрудникам после фиксации выплаты — текст в «Текстах» */}
            <Toggle k="payout_commit_notice_enabled" label="Сообщение после фиксации выплаты"
                    text="После фиксации сотрудники получают «Сообщение от администратора» с периодом выплаты. Текст — в «Настройки → Тексты и шаблоны» («Выплата: сообщение после фиксации»)."
                    checked={cfg.payout_commit_notice_enabled} onChange={(v) => set({ payout_commit_notice_enabled: v })} />
          </SettingsGroup>
        )}

        <SettingsGroup id="texts" open={isOpen("texts")} onToggle={() => toggle("texts")} changed={touched("texts")}
                       title="Тексты и шаблоны" hint="Тексты бота и шаблоны причин">
          {/* 19.12 (ТЗ редизайна): фильтр по 30+ строкам; списки внутри обычных отступов группы —
              подсветка поиска FLASH больше не обрезается по краям (прежний -mx-5 убран) */}
          <label className="flex h-11 items-center gap-2 rounded-xl bg-muted px-3.5">
            <Search className="size-4 shrink-0 text-muted-foreground" />
            <input className="w-full bg-transparent text-[15px] outline-none placeholder:text-muted-foreground"
                   placeholder="Поиск по текстам и шаблонам…" value={textsQuery}
                   onChange={(e) => setTextsQuery(e.target.value)} />
            {textsQuery && (
              <button type="button" aria-label="Очистить" onClick={() => setTextsQuery("")}
                      className="press grid size-8 shrink-0 place-items-center rounded-full text-muted-foreground hover:bg-card">
                <X className="size-4" />
              </button>
            )}
          </label>
          <A k="texts"><TextsCard bare filter={textsQuery} /></A>
          <A k="reasons"><ReasonsCard bare filter={textsQuery} /></A>
        </SettingsGroup>

        {canRates && (
          <SettingsGroup id="fund" open={isOpen("fund")} onToggle={() => toggle("fund")} changed={touched("fund")}
                         title="Финансовая система" hint="Источники, проценты и выключатель. Учёт денег — в «Фонде»">
            <A k="fund-link">
              <div className="space-y-4">
                {/* 25.12 (ТЗ «Меньше кнопок», решение владельца 3): the fund's settings are here; before, the group
                    held a link to them in «Фонд» */}
                <FundSettingsBlock />
                {onOpenFund && (
                  <Button variant="secondary" className="press h-11 w-full justify-between rounded-2xl px-4" onClick={onOpenFund}>
                    Открыть «Фонд» <ChevronRight />
                  </Button>
                )}
              </div>
            </A>
          </SettingsGroup>
        )}

        {dirty && (
          // two rows: with the buttons beside it the text got a strip of 85 px and broke into four lines
          <section className="sticky bottom-28 z-10 space-y-2.5 rounded-3xl bg-hero p-3 pl-5 text-hero-foreground shadow-lift-strong lg:bottom-4">
            <p className="text-[15px] font-semibold leading-tight">
              Несохранённые изменения
              {changedGroups.length === 1 && <span className="block text-xs font-normal leading-snug text-hero-muted">в разделе «{changedGroups[0]}»</span>}
              {changedGroups.length > 1 && <span className="block text-xs font-normal leading-snug text-hero-muted">в {changedGroups.length} разделах</span>}
            </p>
            <div className="flex gap-2">
              <Button variant="ghost" className="press h-11 min-w-0 flex-1 rounded-xl px-3 text-hero-muted hover:bg-white/10 hover:text-hero-foreground"
                      onClick={() => setConfirmUndo(true)}>Отменить</Button>
              <Button className="press h-11 min-w-0 flex-1 rounded-xl bg-white px-4 font-semibold text-hero hover:bg-white/90" disabled={!!busy} onClick={save}>
                {busy === "save" && <LoaderCircle className="animate-spin" />} Сохранить
              </Button>
            </div>
          </section>
        )}
      </div>

      <AlertDialog open={confirmUndo} onOpenChange={setConfirmUndo}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Вернуть как было?</AlertDialogTitle>
            <AlertDialogDescription>
              {changedGroups.length === 1
                ? <>Несохранённые изменения в разделе «{changedGroups[0]}» пропадут — останутся те настройки, что сохранены сейчас.</>
                : <>Несохранённые изменения в {changedGroups.length} разделах ({changedGroups.join(", ")}) пропадут — останутся те настройки, что сохранены сейчас.</>}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Оставить изменения</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl"
                               onClick={() => { setCfg(data.settings); setConfirmUndo(false); }}>
              Вернуть как было
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </FlashContext.Provider>
  );
}

const ARCHIVE_TAGS = ["#нарушение", "#штраф", "#бонус", "#блок", "#пауза", "#роль", "#доступ", "#отчёт", "#выплата"];

function ArchiveCard({ archive }: { archive: SettingsResponse["archive"] }) {
  return (
    <div className="space-y-4">
      <div className="flex items-start gap-3">
        <span className={cn("grid size-10 shrink-0 place-items-center rounded-xl",
          archive.connected ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
          <Archive className="size-5" strokeWidth={1.8} />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-sm text-muted-foreground">
            {archive.connected
              ? `Подключена: ${archive.title || "группа"}. Сюда уходят деньги, статусы и дисциплина.`
              : "Не подключена. События сохраняются в журнале и начнут уходить в группу после подключения."}
          </p>
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {ARCHIVE_TAGS.map((t) => (
          <span key={t} className="rounded-full bg-muted px-2.5 py-1 text-xs font-medium text-muted-foreground">{t}</span>
        ))}
      </div>
      {!archive.connected && (
        <ol className="list-decimal space-y-1 pl-5 text-sm text-muted-foreground">
          <li>Создайте закрытую группу и добавьте в неё бота.</li>
          <li>Владелец отправляет в группе команду <code className="rounded bg-muted px-1.5 py-0.5 text-foreground">/archive_here</code>.</li>
          <li>Отключить — <code className="rounded bg-muted px-1.5 py-0.5 text-foreground">/archive_off</code> там же.</li>
        </ol>
      )}
    </div>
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

/** Piece rates (ТЗ 11.1): used by cards, stats, Excel and as defaults in the payout wizard.
 * 19.12 (ТЗ редизайна): ровный вертикальный список «название + пояснение слева / поле с единицей справа» —
 * без лесенки и узких полей на 360 px; дельта — инфо-плашкой; сброс копилок — полной карточной кнопкой. */
function RatesCard({ cfg, set }: { cfg: ScheduleSettings; set: (p: Partial<ScheduleSettings>) => void }) {
  const [resetting, setResetting] = useState(false);
  const { busy, run } = useAction();
  const productsOn = useProductsEnabled();  // 18.11: the products are off — their rates are hidden
  const delta = Math.max(0, cfg.piece_cap - cfg.rate_base);
  return (
    <div className="space-y-4">
      <h3 className="text-[15px] font-semibold text-foreground">Ставки</h3>
      <p className="text-sm text-muted-foreground">
        Сохраняются кнопкой «Сохранить» — она появится внизу экрана, как только измените значение. В мастере выплаты их можно изменить для одной выплаты.
      </p>
      <div className="divide-y divide-border/60">
        {RATES.filter((r) => productsOn || (r.key !== "alice_rate" && r.key !== "plus_rate")).map((r) => (
          <label key={r.key} className="flex items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium">{r.label}</span>
              <span className="block text-xs leading-snug text-muted-foreground">{r.unit}</span>
            </span>
            <NumberUnit ariaLabel={r.label} className="w-32 shrink-0" unit={r.key === "lazy_day_tolerance" ? "%" : r.key === "lazy_threshold" ? "шт." : "₽"}
                        max={r.key === "lazy_day_tolerance" ? 100 : 100000} value={cfg[r.key] ?? 0}
                        onChange={(v) => set({ [r.key]: v } as Partial<ScheduleSettings>)} />
          </label>
        ))}
      </div>
      {/* 25.12 (ТЗ «Пешеходы» №1): правило v3 — «налог на недобор». Пока выключатель выключен, ни один рубль
          не меняется: правило видно здесь до включения, дни до границы считаются по прежним правилам. */}
      <div className="space-y-3 rounded-2xl bg-muted/40 p-4">
        <label className="flex cursor-pointer items-center gap-3">
          <span className="min-w-0 flex-1">
            <span className="block text-sm font-medium">Налог на недобор (правило v3)</span>
            <span className="block text-xs leading-snug text-muted-foreground">
              С дня включения день копится не всеми штуками, а недобором от личной цели с поправкой на выданное
              команде. Дни до включения — по прежним правилам; выключение возвращает их.
            </span>
          </span>
          <Switch checked={cfg.lazy_shortfall_tax} onCheckedChange={(v) => set({ lazy_shortfall_tax: v })} />
        </label>
        <div className="divide-y divide-border/60">
          <label className="flex items-center justify-between gap-3 py-3 first:pt-0">
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium">Допуск недовыполнения</span>
              <span className="block text-xs leading-snug text-muted-foreground">% личной цели — ровно допуск и меньше: налога нет</span>
            </span>
            <NumberUnit ariaLabel="Допуск недовыполнения" className="w-24 shrink-0" unit="%" max={100}
                        value={cfg.lazy_allowance_pct} onChange={(v) => set({ lazy_allowance_pct: v })} />
          </label>
          <label className="flex items-center justify-between gap-3 py-3 last:pb-0">
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium">Кратность налога</span>
              <span className="block text-xs leading-snug text-muted-foreground">единицы = недобор × кратность, от 1 до 100</span>
            </span>
            <NumberUnit ariaLabel="Кратность налога" className="w-24 shrink-0" unit="×" max={100}
                        value={cfg.lazy_tax_multiplier} onChange={(v) => set({ lazy_tax_multiplier: v })} />
          </label>
        </div>
        <p className="rounded-2xl bg-muted/50 px-3.5 py-2.5 text-xs text-muted-foreground">
          Пример: запрос 50, сделано 44 — недобор 6 (12%). Цель с поправкой на выдачу: 50 × (выдано ÷ план команды).
          При допуске {cfg.lazy_allowance_pct}% и кратности ×{cfg.lazy_tax_multiplier}: 6 × {cfg.lazy_tax_multiplier} = {" "}
          <span className="font-semibold tabular">{6 * cfg.lazy_tax_multiplier}</span> единиц налога. Ровно{" "}
          {cfg.lazy_allowance_pct}% — налога нет. Единицы те же, что в копилке: при выплате оплачиваются по ставке лени.
        </p>
      </div>
      <p className={cn("rounded-2xl px-3.5 py-2.5 text-xs", delta === 0 ? "bg-cancel-soft font-semibold text-cancel" : "bg-muted/50 text-muted-foreground")}>
        Дельта тренеру/инструктору: {delta} ₽ за штуку = предел {cfg.piece_cap} − ставка {cfg.rate_base}.
        {delta === 0 &&
          " Тренерских не будет: «Предел за штуку» должен быть больше ставки (например, 150 ₽ при ставке 120 ₽ — дельта 30 ₽)."}
      </p>
      {/* 18.11: a threshold change must not rewrite the past — wipe the pools and count from today on */}
      <A k="lazy-reset">
        <button type="button" className="press flex h-11 w-full items-center justify-start gap-2 rounded-2xl bg-wait-soft/70 px-4 text-sm font-semibold text-wait hover:bg-wait-soft"
                disabled={!!busy} onClick={() => setResetting(true)}>
          {busy === "lazy-reset" ? <LoaderCircle className="size-4 animate-spin" /> : <RotateCcw className="size-4" />}
          Сбросить копилки налога на лень всем
        </button>
      </A>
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
    </div>
  );
}
