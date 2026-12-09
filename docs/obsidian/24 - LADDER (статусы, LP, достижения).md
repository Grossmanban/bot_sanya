# LADDER — статусы, LP, лидерборд, достижения

**Обновлено:** 2026-12-09 · **Исходники:** `backend/app/ladder.py`, `backend/app/lp.py`, `backend/app/permissions.py`,
`backend/app/api.py`, `backend/app/jobs.py`, `backend/app/notify.py`, `backend/app/bot.py`, миграции 58, 64 (`db.py`)
**ТЗ:** `docs/tz-ladder.md` (утверждено владельцем 01.12). Этап 1 (данные и ядро) выложен; UI сотрудника/админа,
лидерборд, достижения и теги групп — этапы 2–5 (впереди, помечены ниже).

> [!note] Статус внедрения
> **Готово (этапы 1–5, система целиком):** миграция 58, недельные метрики, статусы и рекомендации, исключения,
> журнал LP с защищённой частью, ручной режим владельца, шаблоны LP, API, уведомления и кнопки бота, фоновые задачи;
> **админ-UI**: группа «Карьера» (LADDER, LP, Достижения), LP-блок и тумблер «Управление LP» в «Команде», карточка
> LADDER в «Настройках»; **UI сотрудника**: карточка «Карьера», экраны «Мой статус и LP», «Рейтинг команды»,
> «Мои достижения», эмблемы статусов; **лидерборд** с защитой профилей и топ-5 достижений; **достижения** с каталогом
> владельца, автоопределением и ручным подтверждением; **статусные теги в Telegram-группах** (`setChatMemberTag`).
> Система **выключена по умолчанию** (`ladder_enabled=0`), включает владелец. ТЗ — `docs/tz-ladder.md`.

## Концепция

LADDER — система профессионального роста: статусы **BROKE → GRINDER → CHAMP → HUSTLER → PRIME**, мотивационные
баллы **LP** (не деньги), рейтинг и достижения. Три независимых критерия статуса: производительность, качество,
баланс LP. Ничего не меняется автоматически: система рекомендует, человек подтверждает.

## Нормативы (константы `ladder.py`)

| Статус | Норматив/нед (`NORM`) | Мин. активность (`MIN_ACTIVITY`) | Защищённые LP (`PROTECTED`) | Мин. общий баланс (`MIN_TOTAL`) |
|---|---|---|---|---|
| BROKE | 0 | 0 | 0 | 0 |
| GRINDER | 250 | 125 | 200 | 250 |
| CHAMP | 300 | 150 | 300 | 350 |
| HUSTLER | 400 | 200 | 400 | 450 |
| PRIME | 500 | 250 | 500 | 550 |

Качество допустимо до **30% включительно** (`QUALITY_MAX`). Новый сотрудник — BROKE.

## Недельные метрики (`week_stats`, `ladder_weeks`)

Неделя — пн–вс (`timeutil.week_start`). Кэш `ladder_weeks(user_id, week_start)`:
- **done** = `SUM(fact_volume)` живых (`LIVE`) **неучебных** (`training=0`) смен с `report_state IN ('approved','rejected')`
  и `fact_volume NOT NULL` — **только проверенные**; отклонённые не вычитаются из производительности;
- **rejected** = то же с `report_state='rejected'` (факт при отклонении сохраняется, `reports.py`);
- **pct** = rejected/done×100 (NULL при done=0); **plan** = `SUM(volume)` всех живых неучебных смен недели
  (запрошенный объём = «личный план»); **fulfillment** = done/plan×100 (NULL при plan=0).
- **Поздняя модерация:** хуки `reports.review/manual_result/resolve_no_show` → `ladder.touch_shift_week`
  пересчитывают неделю затронутой смены. Подтверждённое решение хранит снапшот периода в истории.
  **09.12:** корректировка факта выплатой (`payouts.apply_paid_facts`) тоже пересчитывает недели затронутых смен.
- `flags` (quality_over/below_activity/lp_below) и `neutral_kind` (excused/no_tasks) — оценка недели.

## Повышение/понижение (`recommendations_for`, `weekly_job`, `decide_recommendation`)

- Job понедельника `ladder_weekly` (09:00, `jobs.py`, при `ladder_enabled`): пересчитывает прошлую неделю всем
  approved-неblocked, формирует рекомендации (раз на kind+target), снапшот мест (`snapshot_ranks`).
- **Стандартное:** 2 последовательные оценённые недели `qualifies(next(текущий))` → рекомендация на 3-й неделе;
  без перепрыгивания ступеней. **Ускоренное:** любые 4 подряд недели `qualifies(T)` (T выше next) → рекомендация T
  на 5-й неделе (ответ владельца: скользящее окно, без привязки к месяцу).
- `qualifies(T)` = done ≥ NORM[T] и pct ≤ 30. LP проверяется **в момент подтверждения** (`MIN_TOTAL[target]`,
  иначе 409 `lp_insufficient`).
- **Понижение:** 2 недели подряд below_activity ИЛИ quality_over ИЛИ lp_below → рекомендация; целевой статус —
  наивысший с MIN_ACTIVITY ≤ done последней недели (`_suggest_demotion`), админ может выбрать иной (ниже текущего).
  BROKE не понижают.
- **Нейтральные недели** (исключение/мало заданий) пропускаются в сериях, не сбрасывают их.
- Подтверждение — только владелец/админ (право `ladder`); статус присваивается в момент подтверждения
  (`_apply_status` → `ladder_status_history`, снапшот `basis`). Отклонение фиксируется.

## Исключения (`grant_exception`, `ladder_exceptions`)

2 исключения (`excused`) на календарный месяц **на статус** (`exceptions_used`); списывается при согласовании;
при повышении лимит нового статуса снова 2; в начале месяца — 2. `no_tasks` (мало заданий) квоту не расходует.
Исключение делает неделю нейтральной. Причина обязательна. Право `ladder`.

## LP (`lp.py`, `lp_transactions`, `users.lp_total`)

- Баланс = **защищённые** (`protected_of` = min(PROTECTED[статус], lp_total), несгораемые) + **бонусные**
  (`bonus_of` = total − protected). Инвариант `lp_total ≥ protected`, баланс ≥ 0.
- **Только вручную** (`op`): право `lp` (owner/admin/trainer+manages) ИЛИ грант `lp_manage` (любому). Категория из
  шаблона (диапазон, кратность 10) или «Прочее»/свободная (любое целое). Причина обязательна, комментарий опц.
  Списание режет только бонусные (`min(amount, bonus)`); bonus=0 → 422 `nothing_to_deduct`.
- **Аннулирование** (`annul`) — отдельная запись `kind='annul'` (`linked_tx_id`), исходная → `annulled` (не удаляется).
  Возврат начисления ограничен бонусной частью (floor protected). Права: owner/admin — любую; тренер — manages;
  `lp_manage` — только свои операции (`created_by == actor`).
- **Ручной режим владельца** (`manual_status`, `manual_lp`): любой статус; итоговый общий баланс ≥ PROTECTED[статус]
  (иначе 422 `protected_floor`); без уведомлений; записи `kind='manual'` + история статусов + `event_logs`.
- **Шаблоны** (`lp_templates`, CRUD только владелец): seed-категории начисления/списания из ТЗ; «Прочее» free_form.
- **Рекомендации** (`recommendations`, подсказка, не авто): качество pct ≤10→+30, ≤15→+20, ≤20→+10, ≤30→0,
  >30→списание 10–30; производительность fulfillment ≥200→+50, ≥150→+30, ≥120→+10 (только при pct≤30),
  промежуточные — вниз до порога.
- **Журнал** (`journal`): видимость — сотрудник своя, тренер своих, owner/admin всех, `lp_manage` только своя
  (`_may_view` = право `lp`, грант не открывает). Периоды week/month/all: начислено/списано/итог (аннулированные
  исходные исключены). График LP не добавляется.

## Права ([[03 - Роли и права]])

Новые capability: `ladder` (owner/admin), `lp` (owner/admin/trainer), `achievements` (owner),
`achievement_confirm` (owner/admin/trainer). Грант `lp_manage` — **вне CAN**, выдаёт только владелец
(`OWNER_ONLY_GRANTS`), операции любому, историю/профили не открывает. Управляющие права LADDER не выдаются грантом
(`GRANTABLE` исключает ladder/lp/achievements/achievement_confirm).

## API ([[18 - API справочник]])

Сотрудник: `GET /api/ladder/me`, `/api/ladder/me/history?period=`, `/api/ladder/me/status-history`,
`GET /api/ladder/leaderboard` (защита по тумблерам).
Админ: `GET /api/admin/ladder`, `/admin/ladder/recommendations`, `POST …/recommendations/{id}/decide`,
`POST …/{uid}/exception`, `POST …/{uid}/status|lp` (owner), `POST …/{uid}/lp-op`, `POST /api/admin/lp/{tx}/annul`,
`GET /api/admin/lp`, `/admin/lp-recommendations`, `GET/POST/PATCH/DELETE /api/admin/lp-templates`,
`GET /api/admin/ladder/{uid}/status-history`, `POST …/{uid}/hide-history/{hid}`.
Достижения: `GET /api/ladder/me/achievements`; `GET/POST/PATCH/DELETE /api/admin/achievements(/{id})` (owner),
`GET /api/admin/achievement-claims?status=`, `POST /api/admin/achievement-claims` (ручная заявка),
`POST /api/admin/achievement-claims/{id}/decide`. Счётчик `pending`: `achievement_claims`. `GET /api/me`: `ladder_enabled`; `public_user`: `ladder_status`, `lp_total`.
Счётчики `pending`: `ladder_promotions`, `ladder_demotions`.

## Уведомления и бот ([[17 - Уведомления и планировщик]], [[19 - Telegram-бот]])

`notify.ladder_recommendation_new` (админам, кнопки `ladder:ok|no:<id>`), `ladder_status_changed` (сотруднику,
повышение/понижение с периодом и невыполненными условиями), `lp_operation`, `lp_annulled`. Ручной режим молчит.
Callback `ladder:` в `bot.py` (право `ladder`). Тексты inline (паттерн limits).

## Интерфейсы (этап 2, [[20 - Фронтенд Mini App]])

Общие компоненты — `frontend/src/components/ladder/shared.tsx`: `STATUS_META` (скоупленная палитра статусов:
графит/бронза/серебро/золото/платиново-фиолетовый), `StatusChip`, `LpBalanceView`, `balanceOf`/`PROTECTED_LP`
(клиентский расчёт защищённой части), `LpForm` (категория → сумма чипами из диапазона → причина → комментарий;
подсказка-рекомендация системы; «Прочее» — свободный ввод).
- **Админ-панель** (`admin-screen.tsx`): новая группа **«Карьера»** — разделы **LADDER** (need `ladder`) и **LP**
  (need `lp` ИЛИ грант `lp_manage`). `DECIDES` дополнен `ladder` (бейдж «Решений»).
  - `ladder-section.tsx`: карточки рекомендаций (подтвердить/отклонить с причиной; понижение — выбор целевого
    статуса), обзор людей (статус, баланс, неделя, предупреждения), шторка «Исключение» (неделя, вид, причина),
    шторка «История статусов» (скрыть запись от сотрудника), тумблер **«Ручное управление»** (только владелец):
    назначение статуса и общего баланса LP без уведомлений.
  - `lp-section.tsx`: выбор сотрудника, баланс, `LpForm`, журнал с периодами неделя/месяц/всё время и статистикой,
    аннулирование (видимость кнопки по правам), шаблоны категорий (только владелец: создание, вкл/выкл, удаление).
- **Карточка «Команды»** (`team-section.tsx`): блок «LP — начислить/списать» (право `lp` или грант `lp_manage`),
  тумблер **«Управление LP»** (только владелец, `api.admin.setGrants` с `lp_manage`).
- **«Настройки»** (`admin-extra.tsx`): карточка «LADDER — статусы и LP» — тумблер включения и три независимых
  тумблера (запрет перехода в профиль, скрытие ФИО, теги в группах).
- Клиент API (`lib/api.ts`): типы `LadderStatus`/`LpBalance`/`LadderMe`/`LadderRecommendation`/`LpTx`/`LpTemplate`/
  `LpJournal`/`LadderOverviewItem`/`LpRecommendations`/`LadderHistoryItem`; методы `api.ladderMe/ladderHistory/
  ladderStatusHistory` и `api.admin.ladder*`/`lp*`; `User.ladder_status/lp_total`, `Me.ladder_enabled`,
  `Capability` дополнен, `ScheduleSettings` — 4 ключа LADDER.

## UI сотрудника и лидерборд (этап 3, [[20 - Фронтенд Mini App]])

- **Вкладка «Карьера»** (08.12, `components/ladder/career-screen.tsx`, видна при `ladder_enabled`): отдельная
  кнопка нижнего меню вместо разделов в «Профиле»; сегмент-контрол «Статус и LP» / «Рейтинг» / «Достижения»,
  Telegram BackButton возвращает к первому сегменту, deep-link `?open=career`. В шапке приложения — чип статуса
  (`CareerChip` в `mini-app.tsx`: эмблема + [STATUS]), клик открывает вкладку.
- **`components/ladder/career.tsx`**: `CareerView` (эмблема, баланс, три критерия следующего статуса с прогрессом,
  предупреждения, история LP с периодами, история статусов, исключения месяца) и `LeaderboardView` (место, эмблема,
  статус, **«Имя Ф.»/аноним** (08.12), LP, недельная динамика ↑/↓/—, «Неактивен», топ-3 особое оформление, переход
  в профиль только если защита выключена и есть username). `onBack` у видов необязателен (вкладка — без «назад»).
- **`components/ladder/emblem.tsx`**: `StatusEmblem` — **графика заказчика** (08.12): по PNG на статус
  в `frontend/public/ladder/{broke,grinder,champ,hustler,prime}.png` (исходники в `art/ladder/`, 1024×1024 RGBA;
  рабочие копии уменьшены до 256×256 ~80 КБ — мобильная сеть не тянет 9 МБ на пять картинок),
  уличный стиль с названием статуса внутри картинки. Компонент рендерит `<img>` (API `{status, size, animated}`
  прежний, поэтому графика стоит везде: экран статуса 96px, рейтинг 56px, чип шапки 22px); блик — CSS-полоса
  `.ladder-shine`, замаскированная альфой самой картинки (`mask-image`), PRIME быстрее; свечение
  PRIME/HUSTLER — drop-shadow в цветах `STATUS_META` (палитра не менялась). Против «перезагрузки» эмблем
  при переключении вкладок: `link rel=preload as=image` на все пять в `app/layout.tsx` (прогрев кэша при входе)
  и `Cache-Control: public, max-age=300` для `/ladder/*` в spa-обработчике `api.py` (остальная статика — no-cache,
  `/_next/static/` — immutable).
- **Лидерборд** (`ladder.leaderboard`, `GET /api/ladder/leaderboard`): сортировка `lp_total DESC, ранг статуса DESC, id`;
  пересчёт на каждый запрос (без кэша); `week_delta` из снапшота прошлой недели; недельные начислено/списано/итог;
  `inactive` = paused или not_working; blocked, hidden и `rating_exempt` исключены (09.12: тумблер «Не учитывать
  в рейтинге» в «Команде», `users.rating_exempt` — миграция 64, право `work_status`, себе — можно; скрытые из команды
  исключены автоматически и из админ-обзора `ladder.overview`); BROKE/0 видны. **Защита**: при любом включённом
  тумблере не-стаффу не отдаются `user_id`/`telegram_id`/`username`; при `ladder_hide_names` имя → «Сотрудник №N»
  (`users.ladder_anon_no`, случайный уникальный, присваивается при регистрации `svc.fresh_anon_no` и в миграции 58).
  **08.12:** имя в рейтинге — «Имя Ф.» (`svc.short_name`) для всех смотрящих, включая стафф (это экран сотрудника,
  не админка); стафф по-прежнему видит идентификаторы. Достижения в строке (`achievements`) — этап 4.

## Достижения (этап 4, `backend/app/achievements.py`)

- **Каталог** (`ladder_achievements`, CRUD только владелец, право `achievements`): название, описание, редкость
  (common/uncommon/rare/epic/legendary), значок, секретность, тип условия + параметры, награда `{lp?, title?, badge?,
  custom?}`, вкл/выкл, архив (`deleted_at`). Смена условия → `version++` и снапшот в `ladder_achievement_versions`;
  выданные достижения сохраняются, прогресс невыданных пересчитывается.
- **Каталог условий [ТП]** (`CONDITIONS`): `lp_earned`, `lp_balance`, `week_volume`, `status_reached`,
  `weeks_at_status`, `mentoring` (завершённые стажировки как наставник — `applications.trainer_id` + status done),
  `help_count` (начисления LP за помощь), `quality_streak`, `manual` (только ручная выдача).
- **Автоопределение** (`detect`, tick ~5 мин при `ladder_enabled`): выполненное условие без confirmed/pending-заявки
  → pending-заявка (`ladder_achievement_claims`). **Подтверждение** (`decide_claim`, право `achievement_confirm` +
  manages): перепроверка условия (409 `condition_not_met`), confirmed (partial UNIQUE — одноразовость), награда LP
  проводится как ручная операция `lp._apply_op` (категория «Достижение»). Уведомление сотруднику после подтверждения.
- **Ручная выдача** (`create_manual_claim`): только для `manual`-достижений, тренер/админ создаёт заявку.
- **`my_achievements`**: каталог с прогрессом (секретные — заглушка без названия/условия до получения), рекорды
  (высший статус, недельный объём, заработано LP). **`top5`**: 5 самых редких подтверждённых (легендарные→…→обычные,
  внутри редкости — раньше полученные) — в строке лидерборда.
- **UI**: экран «Мои достижения» (`components/ladder/achievements.tsx`, `AchievementsView`, палитра `RARITY_META`),
  админ-раздел «Достижения» (`achievements-section.tsx`: очередь выдачи, история, каталог владельца, ручная выдача).
  Значки топ-5 в строках рейтинга. Кнопки бота `ach:ok|no:<claim>`.

## Статусные теги в группах (этап 5, [[12 - Рабочие группы Telegram]])

- Тумблер `ladder_group_tags`. Метод Telegram **`setChatMemberTag`** (Bot API 10.x): тег обычного участника
  группы/супергруппы, 0–16 символов, без эмодзи; бот должен быть админом с правом **`can_manage_tags`**
  (выдаётся владельцем вручную: настройки группы → администраторы → бот). Проверено по официальной документации.
- aiogram 3.17 метода не знает → **сырой вызов** `bot.session(bot.token, "setChatMemberTag", {...})`
  (`groups.set_member_tag`). `groups.sync_tags` ставит тег = текущий статус каждому участнику (`group_members`),
  заблокированному — пустой; вызывается при подтверждении статуса (`notifier.ladder_sync_tags`) и ежедневной
  задачей `ladder_tags` (09:30). Нет права → однократное предупреждение админам (`raw:ladder_tags_warned`),
  остальное не ломается.

## Данные (миграция 58, [[02 - База данных и миграции]])

`users`: `ladder_status`, `lp_total`, `ladder_anon_no` (случайный уникальный — для анонимного лидерборда, этап 3).
Таблицы: `ladder_weeks`, `ladder_status_history`, `ladder_recommendations`, `ladder_exceptions`, `lp_transactions`,
`lp_templates`, `ladder_achievements`, `ladder_achievement_versions`, `ladder_achievement_claims`,
`ladder_rank_snapshots`. Достижения/лидерборд/теги используют их на этапах 3–5.

## Настройки ([[22 - Настройки приложения]])

`ladder_enabled` (0), `ladder_hide_names` (0), `ladder_block_profiles` (0), `ladder_group_tags` (0) — bool.
Защита лидерборда и теги — этапы 3/5.

## Тесты ([[23 - Тесты и проверки]])

`test_ladder_weeks.py`, `test_lp.py`, `test_ladder_promotion.py`, `test_ladder_permissions.py`;
`test_granular_grants.py` обновлён (lp_manage — особый грант). Лидерборд/достижения — этапы 3–4.

## История изменений

- 2026-12-01 — страница создана: этап 1 LADDER (данные и ядро), миграция 58. ТЗ `docs/tz-ladder.md`.
- 2026-12-01 — этап 2: админ-UI (группа «Карьера», разделы LADDER/LP, LP-блок и тумблер в «Команде», карточка
  в «Настройках»), общие компоненты `ladder/shared.tsx`, админ-эндпоинт истории статусов.
- 2026-12-01 — этап 3: UI сотрудника (карточка «Карьера», экраны статуса/LP и рейтинга), эмблемы `emblem.tsx`,
  лидерборд `GET /api/ladder/leaderboard` с серверной защитой профилей; анонимный номер при регистрации.
- 2026-12-01 — этап 4: достижения (`achievements.py`) — каталог владельца, автоопределение + ручное подтверждение,
  награды LP, секретные, версии условий, топ-5 в лидерборде; экран «Мои достижения» и админ-раздел «Достижения».
- 2026-12-01 — этап 5: статусные теги в группах (`groups.set_member_tag`/`sync_tags`, сырой setChatMemberTag),
  задача `ladder_tags`, синхронизация при смене статуса. Система LADDER реализована целиком (этапы 1–5).
- 2026-12-08 — вкладка «Карьера» в нижнем меню вместо разделов «Профиля» (`career-screen.tsx`), чип статуса в шапке,
  эмблемы с разными силуэтами; имя в лидерборде — «Имя Ф.» для всех (защита и анонимизация прежние).
- 2026-12-08 — эмблемы заменены графикой заказчика (PNG `frontend/public/ladder/`, исходники `art/ladder/`);
  `StatusEmblem` рендерит картинку, блик маскируется альфой PNG.
- 2026-12-09 — «Не учитывать в рейтинге» (`users.rating_exempt`, миграция 64): тумблер в «Команде» убирает человека
  из лидерборда и снапшотов мест (статус и LP целы); скрытые из команды исключены из рейтинга и админ-обзора автоматически.
- 2026-12-09 — корректировка факта выплатой (`payouts.apply_paid_facts`, только вниз) пересчитывает недели LADDER
  затронутых смен; миграция 65 пересчитала прошлые выплаты — нормативы считаются от оплаченного факта.
