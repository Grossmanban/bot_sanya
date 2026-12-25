/**
 * 11.12 (ТЗ финансовой системы, §18): настройки руководителя собраны в сворачиваемые группы, и по ним можно искать.
 * Здесь только данные и поиск — без React: `scripts/settings-groups-check.mjs` прогоняет их в Node.
 *
 * `keys` группы — ключи `ScheduleSettings`, которые она правит: по ним видно, где есть несохранённые изменения.
 * `anchor` строки поиска — ключ настройки (или имя карточки), по ней поиск раскрывает группу и подсвечивает строку.
 */
import type { ScheduleSettings } from "./api";

export type GroupId = "app" | "notify" | "work" | "limits" | "training" | "referral" | "money" | "texts" | "fund";

/** An automatic message of the bot — one line. `extra` — rarely changed, it lives in «Дополнительно». */
export type Row = {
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
  extra?: boolean;
};

export const ROWS: Row[] = [
  { title: "Напоминание накануне", text: "Сотруднику: завтра выход, время, точка и кто ещё на точке.", enabled: "eve_reminder_enabled", time: "eve_reminder_time" },
  { title: "Распред на завтра", text: "Админам: готовый текст распреда для рабочего чата.", enabled: "auto_raspred_enabled", time: "auto_raspred_time" },
  { title: "График на следующую неделю", text: "Тем, кто работает, но ещё ничего не отметил на следующую неделю.", enabled: "week_reminder_enabled", time: "week_reminder_time", weekday: "week_reminder_weekday" },
  { title: "Запрос отчёта", text: "После конца смены бот попросит факт и скриншот.", enabled: "fact_request_enabled", delay: "fact_request_delay" },
  { title: "Напоминание об отчёте", text: "Сотруднику, если отчёт ещё не сдан: за отсутствие отчёта может быть штраф.", enabled: "report_reminder_enabled", lead: "report_reminder_lead" },
  { title: "Кто не сдал отчёт", text: "Список несданных отчётов за день, ожидающих проверки и неявок.", enabled: "report_digest_enabled", time: "report_digest_time", audience: "report_digest_to" },
  { title: "Общая норма выходов", text: "Кто за прошлую неделю вышел меньше нормы — заявка в «Дисциплину». Личная норма задаётся в карточке сотрудника («Команда») и проверяется, даже если общая выключена.", enabled: "attendance_check_enabled", time: "attendance_check_time", fixedDay: "по понедельникам", days: "weekly_attendance_quota" },
  { title: "Отметка графика на завтра", text: "Тем, у кого «Работаю», а на завтра нет ни смены, ни выходного: напоминание. Кто не отметит к сроку — нарушение в «Дисциплину» (по умолчанию 3 штрафные единицы × ставка или «Простить»). «Не работаю» не проверяется. В тот же срок фиксируется смена на завтра: объём и статус больше не меняются, время и точка — до 00:00.", enabled: "daily_mark_enabled", time: "daily_mark_reminder_time", deadline: "daily_mark_deadline" },
  // rarely changed — «Дополнительно»
  { title: "Общий факт: вечером", text: "Владельцам, если общий факт за сегодня ещё не введён.", enabled: "global_actual_evening_enabled", time: "global_actual_evening_time", extra: true },
  { title: "Общий факт: утром", text: "Владельцам, если общий факт за вчера так и не введён.", enabled: "global_actual_morning_enabled", time: "global_actual_morning_time", extra: true },
  { title: "Итоги недели", text: "Админам: план и факт по каждому и файл Excel за прошлую неделю.", enabled: "weekly_report_enabled", time: "weekly_report_time", fixedDay: "по понедельникам", extra: true },
  { title: "Резервная копия базы", text: "Владельцам: файл базы данных каждый день.", enabled: "backup_enabled", time: "backup_time", extra: true },
];

export const AUDIENCES: { value: ScheduleSettings["report_digest_to"]; label: string }[] = [
  { value: "owners", label: "Владельцам" },
  { value: "admins", label: "Владельцам и администраторам" },
  { value: "staff", label: "+ тренерам (по своей сети)" },
];

export type Group = {
  id: GroupId;
  title: string;
  hint: string;
  keys: readonly (keyof ScheduleSettings)[];
  /** the owner's alone: an administrator does not see the group at all */
  owner?: boolean;
};

export const GROUPS: Group[] = [
  { id: "app", title: "Приложение", hint: "Надпись и кнопка в шапке, новогодняя тема и снег, архив ленты",
    keys: ["festive_theme", "snow_enabled", "feed_hide_after_days"] },
  { id: "notify", title: "Уведомления и напоминания", hint: "Что и когда бот пишет сотрудникам и руководителям",
    keys: [...ROWS.flatMap((r) => [r.enabled, r.time, r.weekday, r.delay, r.lead, r.audience, r.days, r.deadline])
             .filter((k): k is keyof ScheduleSettings => !!k),
           "staff_digest_enabled", "staff_digest_every_min", "staff_digest_silent", "staff_digest_quiet",
           "staff_digest_quiet_from", "staff_digest_quiet_to"] },
  { id: "work", title: "График и работа", hint: "Что видят сотрудники в «Графике», точки",
    keys: ["show_colleague_names", "hide_colleague_times", "hide_colleague_locations", "shift_point_locked",
           "points_auto_rating", "analytics_tolerance_hours", "eff_norm_uph", "eff_low_pct", "eff_high_pct",
           "eff_weight_fulfillment", "eff_weight_uph", "eff_weight_quality", "workcheck_remind_every_hours",
           "workcheck_final_time"] },
  { id: "limits", title: "Лимиты и карьера", hint: "Потолок дня, LADDER и LP",
    keys: ["team_limits_enabled", "team_daily_limit", "team_limit_days", "team_limits_show_remaining",
           "limit_request_point", "ladder_enabled",
           "ladder_block_profiles", "ladder_hide_names", "ladder_group_tags", "ladder_instructor_from"] },
  { id: "training", title: "Обучение и группы", hint: "Стажировка, второй этап, группы состава",
    keys: ["internship_units", "second_stage_units", "training_cancel_limit", "main_team_days", "groups_check_time",
           "groups_auto_invite", "experience_directions", "reply_reminder_hours", "reply_overdue_hours"] },
  { id: "referral", title: "Реферальная программа", hint: "Как часто меняются ссылки", keys: ["link_ttl_minutes"] },
  { id: "money", title: "Ставки и расчёты", hint: "За штуку, комиссии, налог на лень", owner: true,
    keys: ["rate_base", "rate_lazy", "lazy_threshold", "lazy_day_tolerance", "lazy_shortfall_tax",
           "lazy_allowance_pct", "lazy_tax_multiplier", "trainer_commission", "instructor_commission",
           "piece_cap", "revenue_per_piece", "alice_rate", "plus_rate", "payout_commit_notice_enabled"] },
  { id: "texts", title: "Тексты и шаблоны", hint: "Тексты бота и шаблоны причин", keys: [] },
  { id: "fund", title: "Финансовая система", hint: "Источники, проценты и выключатель. Учёт денег — в «Фонде»", owner: true, keys: [] },
];

/** Open by default; what the person opened or closed is kept between visits. */
export const DEFAULT_OPEN: GroupId[] = ["app", "notify"];

/** A line of the search: one setting as the person reads it. A row that shows only while its main switch is on
 * names that switch in `parent` — the search lights it up when the row itself is not on the screen. */
export type Hit = { group: GroupId; title: string; anchor: string; extra?: boolean; parent?: string; text?: string; words?: string };

export const SEARCH: Hit[] = [
  ...ROWS.map((r): Hit => ({ group: "notify", title: r.title, anchor: r.enabled, text: r.text, extra: r.extra })),
  // «Приложение»
  { group: "app", title: "Надпись над ролью", anchor: "header-title", words: "шапка заголовок имя ник текст надпись" },
  { group: "app", title: "Кнопка в другой бот", anchor: "global-link", words: "ссылка переход сайт шапка" },
  { group: "app", title: "Новогодняя тема", anchor: "festive_theme", words: "новый год праздник оформление тема гирлянда цвета нарядные" },
  { group: "app", title: "Снег поверх экранов", anchor: "snow_enabled", words: "снег снегопад зима поверх экранов мягкий" },
  { group: "app", title: "Архив целей и событий", anchor: "feed_hide_after_days", extra: true, words: "лента цели события архив" },
  // «Уведомления и напоминания» — служебные
  { group: "notify", title: "Служебные уведомления: сводка", anchor: "staff_digest_enabled", words: "группировать сводка не чаще интервал встал в график выходной заявка" },
  { group: "notify", title: "Служебные уведомления: без звука", anchor: "staff_digest_silent", words: "тихо звук вибрация" },
  { group: "notify", title: "Служебные уведомления: тихие часы", anchor: "staff_digest_quiet", words: "ночь ночью время с до" },
  { group: "notify", title: "Архивная группа", anchor: "archive", extra: true, words: "телеграм telegram журнал деньги статусы дисциплина теги" },
  // «График и работа»
  { group: "work", title: "Замеры: промежуточные скриншоты", anchor: "workcheck_remind_every_hours", words: "замеры скриншот промежуточный контроль работы напоминание часы" },
  { group: "work", title: "Замеры: итоговый скриншот за день", anchor: "workcheck_final_time", words: "замеры скриншот итоговый контроль работы время вечер" },
  { group: "work", title: "Имена коллег в графике", anchor: "show_colleague_names", words: "коллеги кто выходит имена видимость" },
  { group: "work", title: "Скрывать время начала работы", anchor: "hide_colleague_times", words: "коллеги смены во сколько" },
  { group: "work", title: "Скрывать рабочие точки", anchor: "hide_colleague_locations", words: "коллеги занятость места видимость" },
  { group: "work", title: "Запретить самостоятельно выбирать точку", anchor: "shift_point_locked", words: "запись смена распределение по точкам назначает тренер" },
  { group: "work", title: "Автоматическая оценка точек", anchor: "points_auto_rating", words: "рейтинг оценка точек дни недели система статистика" },
  { group: "work", title: "Аналитика: погрешность времени", anchor: "analytics_tolerance_hours", extra: true, words: "отчёты производительность ед в час вычитать" },
  // 25.12 (ТЗ «Пешеходы» №2): слой «Эффективность»
  { group: "work", title: "Эффективность: норма ед/час", anchor: "eff_norm_uph", words: "оценка эффективность норма единиц час человека" },
  { group: "work", title: "Эффективность: граница «ниже нормы»", anchor: "eff_low_pct",
    words: "оценка эффективность зона статус порог ниже нормы процент" },
  { group: "work", title: "Эффективность: граница «выше нормы»", anchor: "eff_high_pct",
    words: "оценка эффективность зона статус порог выше нормы процент" },
  { group: "work", title: "Эффективность: веса оценки", anchor: "eff_weight_fulfillment",
    words: "оценка эффективность веса баллы выполнение качество ед в час сумма сто" },
  // «Лимиты и карьера»
  { group: "limits", title: "Командные лимиты объёма", anchor: "team_limits_enabled", words: "лимит лимиты объём день неделя потолок остаток разрешение штуки" },
  { group: "limits", title: "Показывать доступный объём сотрудникам", anchor: "team_limits_show_remaining", parent: "team_limits_enabled", words: "остаток цифры лимиты что видят сотрудники" },
  { group: "limits", title: "Точка в заявке сверх лимита", anchor: "limit_request_point", parent: "team_limits_enabled", words: "заявка разрешение точка сверх лимита обязательна" },
  { group: "limits", title: "LADDER — статусы и LP", anchor: "ladder_enabled", words: "карьера рейтинг лидерборд достижения статус lp теги профиль фамилии" },
  { group: "limits", title: "Запретить переход в профиль из рейтинга", anchor: "ladder_block_profiles", parent: "ladder_enabled", words: "рейтинг профиль открыть" },
  { group: "limits", title: "Скрыть ФИО в рейтинге", anchor: "ladder_hide_names", parent: "ladder_enabled", words: "имена фамилии рейтинг анонимно" },
  { group: "limits", title: "Статусные теги в Telegram-группах", anchor: "ladder_group_tags", parent: "ladder_enabled", words: "теги группы telegram статусы" },
  { group: "limits", title: "Заявка на инструкторство с статуса", anchor: "ladder_instructor_from", words: "инструктор заявка карьера статус порог champ" },
  // «Обучение и группы»
  { group: "training", title: "Стажировка и второй этап", anchor: "internship_units", words: "единицы обучение отмены к оплате" },
  { group: "training", title: "Группы «Предзакреп» и «Основная команда»", anchor: "main_team_days", words: "состав приглашения сверка дни" },
  { group: "training", title: "Приглашать автоматически", anchor: "groups_auto_invite", words: "приглашения группы состав" },
  { group: "training", title: "Опыт работы в анкете: направления", anchor: "experience_directions",
    words: "анкета кандидат опыт работы направления продажи промоутер обзвон люди регистрация" },
  { group: "training", title: "Срок ответа кандидата", anchor: "reply_reminder_hours",
    words: "напоминание просрочено актуализация анкета приглашение обучение часы сутки кандидат ответ обновить повторное сколько раз refresh_remind_max" },
  // 25.12 (ТЗ «Пешеходы» №14): the repeat hint for fines — counters only, the decision stays with the human
  { group: "training", title: "Подсказка о повторных нарушениях", anchor: "repeat_count",
    words: "дисциплина нарушения повтор штраф подсказка категория норма выходов неявка отчёт недобор окно дней" },
  // «Реферальная программа»
  { group: "referral", title: "Реферальные ссылки меняются", anchor: "link_ttl_minutes", words: "ссылка qr код таймер рефералы частота" },
  // «Ставки и расчёты» — только владельцу
  { group: "money", title: "Ставки", anchor: "rate_base", words: "ставка налог на лень комиссия тренер инструктор предел доход алиса плюс за штуку порог допуск" },
  { group: "money", title: "Налог на недобор (правило v3)", anchor: "lazy_shortfall_tax", words: "налог на лень недобор допуск кратность множитель включить правило v3 штраф" },
  { group: "money", title: "Сбросить копилки налога на лень всем", anchor: "lazy-reset", words: "обнулить сброс копилки налог на лень" },
  { group: "money", title: "Сообщение после фиксации выплаты", anchor: "payout_commit_notice_enabled", words: "выплата уведомление рассылка сотрудникам после фиксации отключить сообщение администратора" },
  // «Тексты и шаблоны»
  { group: "texts", title: "Тексты сообщений", anchor: "texts", words: "текст сообщения формулировки бот" },
  { group: "texts", title: "Шаблоны причин", anchor: "reasons", words: "причины комментарий штраф бонус отказ" },
  // «Финансовая система» — только владельцу
  { group: "fund", title: "Настройки фонда", anchor: "fund-link", words: "фонд финансы деньги проценты распределение резерв бюджет взносы расходы сверка источник подписки сборы выключатель" },
];

const norm = (s: string) => s.toLowerCase().replace(/ё/g, "е");

/** Every word of the query (from two letters) must be in the line's title, description or keywords;
 * the lines whose title starts with the first word come first. */
export function findSettings(query: string, owner: boolean): Hit[] {
  const words = norm(query).split(/\s+/).filter((w) => w.length >= 2);
  if (!words.length) return [];
  const titles = Object.fromEntries(GROUPS.map((g) => [g.id, g.title]));
  const ownersOnly = new Set(GROUPS.filter((g) => g.owner).map((g) => g.id));
  return SEARCH
    .filter((h) => owner || !ownersOnly.has(h.group))
    .map((h) => ({ h, hay: norm(`${h.title} ${h.text ?? ""} ${h.words ?? ""} ${titles[h.group]}`) }))
    .filter(({ hay }) => words.every((w) => hay.includes(w)))
    .sort((a, b) => Number(norm(b.h.title).startsWith(words[0])) - Number(norm(a.h.title).startsWith(words[0])))
    .map(({ h }) => h);
}

/** The saved list of open groups (or open «Дополнительно» blocks): unknown names are dropped. */
export function parseList(raw: string | null | undefined, known: readonly string[]): string[] | null {
  if (!raw) return null;
  try {
    const list = JSON.parse(raw);
    if (!Array.isArray(list)) return null;
    return list.filter((x) => typeof x === "string" && known.includes(x));
  } catch {
    return null;
  }
}
