# Справочник REST API

**Обновлено:** 2026-12-17 · **Исходники:** `backend/app/api.py` (все маршруты), фронтенд-клиент `frontend/src/lib/api.ts`

## Общие правила

- Префикс `/api`. Документация (`/docs`) отключена.
- Авторизация: заголовок `X-Telegram-Init-Data` (подпись Telegram, проверяется на каждом запросе, см. [[01 - Архитектура и стек]]). Ошибки: 401 `unauthorized` (подписи нет или она поддельная), 401 `init_data_expired` (подпись старше
`init_data_max_age` = суток — приложение открыто слишком давно; клиент показывает экран «Обновите приложение», 09.12), 403 `not_registered`/статус/`blocked`/`forbidden`.
- Мутации требуют `idempotency_key` (повтор запроса безопасен). Ошибки домена: `{"detail": "...", "code": "..."}` c HTTP 4xx/409.
- Права: зависимость `staff(capability)` + `require(actor, capability, user_id)` для действий над конкретным человеком ([[03 - Роли и права]]).
- Медиа-GET (фото отчётов, призов, «Алисы», аватаров, картинок методичек) — открытые, но по подписанным ссылкам с `exp`/`sig`.
- Статика Mini App: `GET /healthz`, всё остальное — из `FRONTEND_DIST`.

## Профиль и доступ сотрудника

| Метод и путь | Что |
|---|---|
| `GET /api/me` | всё о текущем: user, role_title, capabilities, products, manageable_products, training, manuals, internship, pricing, global_link, header, events, `festive_theme`, `header_image_url` (10.12); 24.11: `pricing.point_locked` — настройка «Запретить самостоятельно выбирать точку» действует на этого человека |
| `POST /api/register` | анкета кандидата |
| `GET /api/me/referrals` · `/qr` | реферальная ссылка (TTL, секунды), QR SVG, список приглашённых; 19.11: у каждого `hidden` и `bonuses [{stage, amount, paid, status}]` — бонус «ждёт выплаты» (`active`) / «выплачен» (`offset`), статус меняет только выплата |
| `POST /api/me/referrals/{app}/hide` | 19.11: `{on}` — пригласивший скрывает своего реферала из списка (чужой — 403 `forbidden`) |
| `PATCH /api/me/work-status` | «Работаю/Не работаю» (18.11: сам сотрудник больше не переключает — 403; персонал свой статус меняет) |
| `PATCH /api/me/notifications` | включить/выключить напоминания |
| `POST /api/profile-link` | карточка человека без username (в чат с ботом) |
| `GET /api/points` | справочник точек; 24.11: каждая несёт `bonus {tiers: [{from, amount}], days: [0..6]}` (пустые `tiers` — надбавки нет); 11.12: `capacity_days {"6": 1}` — лимиты людей по дням недели |

## Профиль, реквизиты, история, смены

`GET/PUT /api/me/payment-profile` · `GET/POST /api/me/profile` (заявка) · `GET /api/me/penalties` (штрафы/бонусы) ·
`GET /api/me/finances` · `GET /api/schedule/week?offset=` · `GET /api/history` ·
`POST /api/shifts/create` · `PATCH /api/shifts/{id}` · `POST /api/shifts/{id}/cancel|restore|contact-admin|report` ·
`POST /api/shifts/pre-declare-off` · `POST /api/shifts/{id}/clear-off` · `GET /api/media/report/{id}`.
24.11: в `create`/`edit`/`restore` поле `location` может быть `null`/`""` — смена без точки (при включённой настройке
«Запретить самостоятельно выбирать точку» для сотрудников; иначе пустая точка — 422 `bad_location`). Сотруднику с запретом
назвать точку — 403 `point_locked`; при `edit`/`restore` пустая точка сохраняет назначенную, другая — 403. В карточке смены
(`serialize_shift`) точки с надбавкой несут блок `location_bonus {point, tiers, days, weekday_ok, paid_now, next, reached}`.
01.12: при включённых командных лимитах `create`/`edit` (смена объёма)/`restore` могут вернуть 409 `limit_full`
(день заполнен, нет одобренного исключения); `GET /api/schedule/week` несёт блок `limits`
(`enabled, show_numbers, is_staff, show_history, week{done, requested, limit}, days[{date, limit, reserved, available, done, over, state, my_request}]`;
`show_history` — личный тумблер «объём прошлых дней» смотрящего (11.12): открывает ему `limit`/`done` прошедших дней даже при `show_numbers=false`, `reserved`/`available` остаются скрыты).
Запросы исключения: `POST /api/limit-requests` `{date, volume, comment?, idempotency_key}` (409 `already_pending`,
409 `limits_off`), `POST /api/limit-requests/{id}/cancel` (своя, только pending), `GET /api/limit-requests/mine`.
10.12: `GET /api/schedule/week` несёт `last_shift` — последняя смена человека с временем и объёмом (`{date, start_time,
end_time, location, volume}` или `null`), шаблон новой записи «как в прошлый раз» ([[04 - Смены и график]]).
10.12: там же `norm` — индикатор «Норма выходов»: `{required, done, left, days_left, state: "ok"|"progress"|"risk",
personal}` — норма недели, сколько выходов записано и сколько осталось, дней недели до конца (сегодня считается; для
следующей — 7), `risk` — дней меньше, чем нужно выходов, `personal` — норма личная. `null`, когда нормы для человека
нет: общая выключена и личной нет, либо понедельничная проверка его не касается (руководители, «Без штрафов», «Не
требовать график», «Не работаю», принятый в этой неделе). Считается `violations.week_progress` по правилу проверки
([[15 - Дисциплина]]).
11.12: там же в `days[]` — `points_limit`: лимит людей в силе в этот день по точкам (`{"Европа": 1}` — свой для этого дня
недели, иначе общий; только точки с лимитом), форма записи показывает «занято 0 из 1» по нему; при скрытых точках — `{}`.
Запись (`create`/`edit`/`restore`) и «Назначить» считают тот же лимит — 409 `point_full` ([[04 - Смены и график]]).

## Контакты для связи и «Обзвон» (10.12)

Сотрудник — `GET /api/me/contacts` · `POST /api/me/contacts` `{contacts: [{phone, label?}], idempotency_key}`: заявка на номера
(первый — основной, всего 1–5; 422 `required` / `too_many` / `duplicate_phone` / `bad_phone` / `no_changes`, 409 `pending` —
предыдущая ещё на рассмотрении). Российские номера нормализуются к `+7…`, номер другой страны остаётся со своим кодом.
Руководителю (модули `backend/app/contacts.py`, `backend/app/calllist.py`):

| Метод и путь | Что |
|---|---|
| `GET /api/admin/users/{uid}/contacts` | номера человека, состояние заявки, журнал; `can_edit` — право `contacts` на этого человека. Видит тот, кто видит карточку человека или его в «Обзвоне» |
| `PUT /api/admin/users/{uid}/contacts` | вписать номера сразу (право `contacts`): ожидавшая и отклонённая заявки гасятся как `stale` |
| `GET /api/admin/call-list?day=ГГГГ-ММ-ДД` | список на день (без дня — завтра). Право `schedule`, сфера как в «Команде» без себя. Каждый человек: `contacts`, `shift` (запись этого дня), `call` (последняя строка дня: `result` NULL — звонок начат, итог не отмечен), `attempts` |
| `POST /api/admin/call-list/{uid}/call` | `{day, contact_id?}` — нажатие на номер: попытка записывается сразу, после возврата карточка спрашивает итог |
| `POST /api/admin/call-list/{uid}/result` | `{day, result, note?, contact_id?}`, `result` = `yes` / `no` / `later` / `no_answer` / `wrong`. Открытая попытка получает итог, иначе пишется новая строка. `wrong` требует `contact_id` (422 `contact_required`): номер снимается, человек получает просьбу указать верный; у звонящего без права `contacts` номер остаётся, итог сохраняется |
| `POST /api/admin/call-list/{uid}/schedule` | `{day, start_time, end_time, volume, location?}` — «В график»: новой смены нет — создаётся активная (точка может быть назначена позже); выходной, отмена или отклонённая срочная запись уступают место (старая строка — `withdrawn`); существующая смена — правится время, точка, объём; окончательная отмена со штрафом возвращается как «Вернуть в график». Сотрудник получает сообщение |
| `GET /api/admin/call-list/{uid}/history` | журнал звонков человека, новые сверху |
| `POST /api/admin/call-list/{uid}/ask-number` | `{idempotency_key}` — «Попросить номер» на карточке без номера: право `remind_profiles` (та же сфера — своим людям). Человек получает в боте личное сообщение (текст `contacts_reminder` из «Настройки → Тексты и шаблоны → Тексты сообщений»). Только без подтверждённого номера (409 `has_contacts`), одному человеку не чаще раза в 10 минут (409 `asked_recently`); повтор того же запроса ничего не шлёт. В журнале — событие `CONTACTS_ASKED` |

Прошедший день в «Обзвоне» — только просмотр (409 `past_date` на `call`/`result`/`schedule`). Заявки на номера решаются
теми же `GET /api/admin/profile-requests` и `POST /api/admin/profile-requests/{id}/decide` (вид `contacts`; тренер и
инструктор видят и решают только заявки своих людей — [[03 - Роли и права]]).

## Цели и события (сотрудник)

`GET /api/events` · `GET /api/events/{id}` · `POST /api/events/{id}/entries` (заявка: число+фото) ·
`GET /api/archive` · `GET /api/goals` · `POST /api/goals/{id}/join` · `GET /api/media/prize_{kind}/{id}` · `GET /api/media/event/{id}`.

**10.12, события.** `GET /api/events` (лента) и `GET /api/events/{id}` несут по событию: `mode` — `first_to_reach` |
`accumulative` | `raffle`; `server_now` — часы сервера (по ним все экраны крутят колесо одновременно); `audience
{kind: all | network | people, count}`; `participants`, `with_result`; `leaderboard[]` — все участники, у кого результата
нет — `has_result: false`, у каждой строки `elapsed_min` (минуты от старта события до подачи), `pace` (шт./час, пол
5 минут) и `in_raffle`; `winners_count`; `summary` после финиша — `took_part`, `participants`, `best_pace` (нужна четверть
часа за результатом), `fastest {minutes}`; `my` — `participating`, `joined_at`, `has_result`, `elapsed_min` (сколько
человек в событии), `pace`, `in_raffle` и заявки с их `elapsed_min`/`pace`; для колеса — блок `raffle` (описан ниже, в
разделе админа). Событие для выбранных людей доступно только им, его создателю и руководителям этих людей (остальным 404).
Заявка (`POST …/entries`): в гонке и в колесе число не меньше цели/порога (409 `below_target`); кто уже в колесе, повторно
не подаёт (409 `already_in_raffle`).

**10.12, дуэли ([[27 - Дуэли]]).** `GET /api/duels` → `{items: [дуэль…]}` — дуэли человека (ждущая его ответа — первой,
дальше открытые, новые раньше; завершённые держатся в списке `feed_hide_after_days` дней, несостоявшиеся — сутки);
`GET /api/duels/{id}` → `{duel}` (404 чужая). `POST /api/duels/{id}/accept` и `…/decline` `{idempotency_key}` →
`{duel, changed}`; повтор того же запроса ничего не меняет, даже когда дуэль уже закрылась. `POST /api/duels/{id}/entries?value=&idempotency_key=`
(raw-тело — скриншот, как у заявки события) → `{duel, changed}`: только по заявкам (`source = entries`), только пока идёт,
одна заявка на проверке за раз, со статусом «Работаю», в гонке — число не меньше цели (409 `below_target`). Отказы: 404
`not_found`; 409 `closed` (не ждёт ответа / уже завершена), `expired` (время на ответ вышло), `already_accepted`,
`not_started`, `over`, `pending` (предыдущая заявка ещё на проверке), `nothing_to_submit` (по отчёту и событию сдавать
нечего). Картинки: `GET /api/media/duel/{id}` (картинка дуэли), `GET /api/media/duel_entry/{id}` (скриншот заявки) —
подписанные ссылки, как остальные медиа. `GET /api/me`: поле `duels` — сколько у человека дуэлей (вкладка «События» видна,
если есть событие или дуэль).

Карточка дуэли (`duels.view`): `id`, `title`, `description`, `description_html`, `photo_url`, `created_at`, `starts_at`,
`ends_at`, `accept_until`, `status` (`offered`/`active`/`finished`/`declined`/`expired`/`cancelled`), `phase` для экрана —
`offered` (ждёт ответа) | `upcoming` (оба согласны, до старта) | `live` | `review` (время вышло, последние результаты на
проверке) | `finished` | `declined` | `expired` | `cancelled`; `version`, `source`, `format`, `target`, `rule` («Кто первым
сделает 30 шт. — по заявкам»), `how_to_win`, `report_date`, `event {id, title, status}`; `a` и `b` — соперники
`{user_id, name, accepted, score, pending, won, lost}` (сопернику другой показан как «Имя Ф.», руководителю — ФИО);
`stake {type, amount, text, line}`; `stake_outcome` (после финиша: «Штраф 3 шт. — начислен», «Ставка не начислена: …»);
`stake_txs`; `result` (`win`/`draw`/`none`), `winner_id`, `finished_at`, `reason`, `server_now`, `can_manage`; `entries[]` —
результаты (руководителю — все, сопернику — только свои; `elapsed_min` — минут от старта дуэли до подачи); `my` — для
соперника: `accepted`, `rival_accepted`, `rival_refused`, `rival_name`, `can_answer`, `score`, `rival_score`, `pending`,
`can_submit`, `not_working`, `won`, `lost`; для руководителя — `null`.

## «Работа» (продукты; `{product}` = alice | plus)

> [!warning] 18.11: раздел выключен — `products.PRODUCTS_ENABLED = False`; все маршруты «Работы», «Алисы» и
> продуктовых выплат отвечают `409 products_disabled`, разделы в приложении скрыты. Возврат — `True`.

`GET /api/work` (список доступных) · `GET /api/work/{product}` · `POST …/start` · `POST …/{task}/scanned` ·
`PUT/DELETE …/{task}/photo/{stage}` · `POST …/{task}/goto/{stage}` (назад) · `POST …/{task}/next` · `POST …/{task}/finish` ·
`POST …/{task}/retry` · `POST …/{task}/abandon` · `GET /api/media/alice/{photo}` · `GET /api/media/aliceqr/{qr}`.
Обучение: `GET /api/manuals` · `GET /api/manuals/{id}` · `POST /api/manuals/{id}/sections/{sid}/read` · `GET /api/media/manualimg/{id}` · `GET /api/media/avatar/{user_id}`.

## Админ: команда, доступ, группы

`GET /api/admin/users` (скрытые из команды не отдаются вовсе) · `GET /api/admin/team` (18.11: держателю `money` — `lazy_pool`, копилка налога на лень человека; карточки несут `hidden`, «Команда» уносит их под «Скрытые») ·
`POST /api/admin/team/{uid}/role|access|state|work-status|norm|network|instructor|rates|training-access|products|manuals|payment-profile|profile`
(`work-status`, 18.11: `{work_status}` — переключают только начальники: инструктор своим, тренер своей сети, админ/владелец любому; 403 у чужих;
`rates` (19.11): тело с `fines_exempt` — при `true` висящие нарушения и неявки человека прощаются, ответ несёт `cleared {violations, no_shows}`) ·
`POST /api/admin/team/{uid}/hide` `{on}` (право `block`): «Скрыт из команды» для любого принятого (01.12; иначе 409 `not_approved`), не себе (409 `self`), владельца скрывает только владелец (403 `owner_only`); `users.hidden_at`, событие `MEMBER_HIDDEN`; разблокировка скрытие не снимает; скрытые исключены из рассылок, напоминаний, мастера выплат (в т.ч. `show_blocked`), пикеров и счётчиков ·
`POST /api/admin/team/{uid}/schedule-exempt` `{on, idempotency_key}` (01.12, право `work_status`, сфера `manages`): «Не требовать график» — `users.schedule_exempt` (миграция 55), событие `SCHEDULE_EXEMPT_SET`; не себе (409 `self`), цель approved (409 `not_approved`); при включении прощаются висящие нарушения `unmarked`; ответ `{user, cleared}`; человек исчезает из «Дня»/счётчиков/напоминаний, автопроверки и ручной штраф за день его не касаются (409 `exempt`) ·
`POST /api/admin/team/{uid}/assign-exempt` `{on, idempotency_key}` (09.12, право `work_status`, сфера `manages`, себе — можно): «Не показывать в распределении» — `users.assign_exempt` (миграция 63), событие `ASSIGN_EXEMPT_SET`; цель approved (409 `not_approved`); ответ `{user}`; человек исчезает из «Смены → Распределение» у всех, включая себя (`assign.may_assign` — false, назначение 403 `forbidden`); смены и «День» не затрагиваются ·
`POST /api/admin/team/{uid}/rating-exempt` `{on, idempotency_key}` (09.12, право `work_status`, сфера `manages`, себе — можно): «Не учитывать в рейтинге» — `users.rating_exempt` (миграция 64), событие `RATING_EXEMPT_SET`; цель approved (409 `not_approved`); ответ `{user}`; человек вне рейтинга LADDER (`ladder._ranked`) и снапшотов мест, статус и LP целы; скрытые из команды исключены из рейтинга и `ladder.overview` автоматически ·
`POST /api/admin/team/{uid}/limits-history` `{on, idempotency_key}` (11.12, право `work_status`, сфера `manages`, себе — можно): «Показывать объём прошлых дней» — `users.limits_history` (миграция 78), событие `LIMITS_HISTORY_SET`; цель approved (409 `not_approved`); ответ `{user}`; в «Графике» у человека прошедшие дни показывают факт против лимита («Сделано 430 из 400»), `week_limits.show_history` открывает ему `limit`/`done` даже при выключенной общей видимости; только отображение — резерв, блокировка записи и исключения не меняются ·
`POST /api/admin/team/{uid}/delete` `{idempotency_key}` (01.12, право `delete_accounts` — owner, выдаваемое, опасное): полное удаление аккаунта со всеми данными (смены, отчёты, деньги, анкеты, ссылки, гранты, журнал человека), чужие ссылки на него обнуляются; нельзя владельца (409 `owner`) и себя (409 `self`); перед удалением — исключение из групп Telegram; в журнале `ACCOUNT_DELETED` под актором; ответ `{deleted, changed}`; после удаления живая ссылка регистрирует человека с нуля ·
`POST /api/admin/team/{uid}/grants` — личные разрешения (30.11): тело `{grants: {capability: bool}, idempotency_key}` —
частичная карта, выдаётся любая capability кроме `roles`/`grants` (422 `bad_capability`), цель — approved, не владелец
(409 `owner`), не себе (409 `self`), не заблокированный (409 `blocked`); ответ `{user, grants: [capability…], changed}`,
в `GET /api/me` и «Команде» `grants` — список capability · `GET /api/admin/grants-catalog` (право `grants`) — каталог
выдаваемых прав: `{groups, items: [{capability, title, hint, group, danger, implies}]}` ·
инвайты `GET/POST /api/admin/invites`, `/{id}/revoke|qr`, `POST /api/admin/invites/rotate` · попытки доступа
`GET /api/admin/access-attempts`, `POST /api/admin/access-attempts/restore` · группы `GET/POST /api/admin/groups(/check|/invite|/mode|/not-newbie|/remove)`.

## Админ: смены, день, отчёты, дисциплина, факт дня

`GET /api/admin/raspred(/today|/tomorrow)` · `GET /api/admin/day` · `POST /api/admin/day/{day}/mark|remind|fine` ·
`GET /api/admin/reports(/counts)` · `GET /api/admin/stats` · `GET /api/admin/penalties` · `PATCH /api/admin/shifts/{id}` ·
аналитика (09.12, право `analytics`) `GET /api/admin/analytics/people?show_blocked=` · `GET /api/admin/analytics/person?user_id=&from=&to=` · `POST /api/admin/analytics/quality` · `GET /api/admin/analytics/series` · `GET /api/admin/analytics/team` · `GET /api/admin/analytics/bounds` · `POST /api/admin/analytics/export` · `GET /api/admin/analytics/trends` ·
`POST /api/admin/shifts/{id}/review|review-fine|no-show|result|delete` · `GET /api/admin/violations` · `POST /api/admin/violations/scan` ·
`POST /api/admin/violations/{id}/fine|waive` · `GET /api/media/violation/{id}/{index}` ·
факт дня `GET /api/admin/day-actuals?days=N` (1–400, по умолчанию 14 — история за всё время, 10.12), `POST /api/admin/day-actuals/{day}`, `POST …/{day}/annul` · `GET /api/media/tx/{id}`.
**«Оштрафовать» при проверке (09.12)**: `POST /api/admin/shifts/{id}/review-fine` (право `review`; тело `{units, comment?,
idempotency_key}`) — штраф в единицах, отчёт НЕ закрывается (`report_state` остаётся `pending_review`, «Принять» доступно
после). Ответ `{tx, changed}`; `source=review_fine` (один живой на смену, повтор заменяет), принятие/ручной результат его
не снимают. Отказы: 409 `no_report` (нет отчёта), 409 `shortfall_fine_blocked` (недобор ждёт факт дня). Тренер/инструктор —
заявка `pending_admin_approval`. См. [[05 - Отчёты и факт дня]].
**Аналитика (09.12, право `analytics`)**: `GET /api/admin/analytics/people?show_blocked=` → `{items: [{user_id, name,
username, telegram_id, blocked, network_id}]}` (заблокированные — только по тумблеру, скрытые исключены всегда);
`GET /api/admin/analytics/person?user_id=&from=&to=` → `{user, from, to, volumes, fines, productivity, quality}` — объёмы
(% = сумма факт / сумма запрос), штрафы (разбивка по источникам), ед/час с погрешностью `analytics_tolerance_hours`
и защитами, качество по неделям. Сфера — `visible_ids(admin, "analytics")` / `require(admin, "analytics", user_id)`;
грант открывает всех. Отказы: 422 `bad_range`, 404 `not_found`, 403 `forbidden`.
`POST /api/admin/analytics/quality` `{user_id, week_start, pct, comment?, idempotency_key}` → `{mark, changed}` —
оценка качества 0–100 за неделю (нормализуется к понедельнику), журнал дописывается (история кто/когда), повтор по
ключу не двоит; 422 `bad_pct`. `GET /api/admin/analytics/series?user_id=&from=&to=&granularity=day|week` →
`{granularity, buckets[{start,end,requested,done,pct,fines,confirmed_shifts,units_per_hour}], truncated}` — динамика
для графика (день ≤120 / неделя ≤104 бакетов, последние); нет данных — объёмы 0, pct/ед-час null; 422 `bad_granularity`.
`GET /api/admin/analytics/team?from=&to=&show_blocked=` → `{people[], totals, weekdays[7], problems[]}` — аналитика
команды в сфере актёра (массовые запросы), дни недели, проблемные (пороги: выполнение <70%, штрафы ≥1000 ₽, ед/час <3,
нет подтверждённых отчётов). `GET /api/admin/analytics/bounds` → `{first_shift, first_fine, first_quality, first_date}` —
первые дни хранения данных в сфере (для «всё время», null если данных нет). `POST /api/admin/analytics/export`
`{date_from, date_to, show_blocked?, user_id?, compare_from?, compare_to?}` → `{ok}` — «Экспорт анализа» в Excel
(листы Команда/Сотрудники/Дни/Штрафы/Качество/Производительность/Сравнение, исходные+расчётные), файл уходит в бот
(`send_document`); 503 `no_bot`, 502 `send_failed`. `GET /api/admin/analytics/trends?user_id=&weeks=` →
`{from, to, weeks[], direction{pct,units_per_hour,done}}` — тренд по последним завершённым неделям (2–26),
направление up/down/flat (порог 2%) или null при <2 точках. Сравнение периодов на фронте — отдельного эндпоинта
нет (фронт зовёт `person` дважды); рейтинг сотрудников — сортировка `team` на фронте. См. [[25 - Аналитика сотрудников]].
точки `GET/POST /api/admin/points`, `PATCH /api/admin/points/{id}` (право `points`; тело `{name?, capacity?, clear_capacity?,
active?, bonus?, rating?, capacity_days?}`, `bonus: {tiers: [{from, amount}], days}` — до 5 ступеней, `null` снимает надбавку,
без ключа не трогает; 422 `bad_bonus` по неверной надбавке). **Точки: карточка и статистика (11.12)**: `GET` отвечает
`{items, auto_rating}` — каждая точка несёт `capacity_days` и карточку `created_days, outings_30, people_30, rank_30
{place, of} | null, rating, auto, effective, hints, facts` (по дням недели `"0"…"6"`: `rating` — оценки
руководителя, `auto` — системы, `effective` — действующие, `good`/`avg`/`bad`/`none`; `hints` — строки-подсказки за
90 дней предложением, «По пятницам за 90 дней 3 выхода, план на 90 %»; `facts` — те же числа короткой строкой для
списка под оценками системы, «3 выхода, план 90 %»); `auto_rating` — включён ли тумблер «Автоматическая оценка точек». `rating` и `capacity_days` в теле —
`{день недели: значение}` (`{"0": "good"}`, `{"6": 1}`): `null` в значении очищает день, пустой объект — все дни, без
ключа не трогает; неверные — 422 `bad_rating` / `bad_capacity_days`. `GET /api/admin/points/{id}/stats?period=month|quarter|all`
(право `points`) — статистика точки за 30 / 90 дней / всё время: `{point {id, name}, period, days, from, to, created_days,
outings, confirmed, people, fact, plan, plan_pct, weekdays [{weekday, outings, confirmed, plan_pct}], people_top [{name,
outings}] (до 8), rank {place, of} | null}`; 404 `not_found`, 422 `bad_period`. Правила подсчёта — [[04 - Смены и график]].
**Распределение по точкам** (24.11, право `assign_points`): `GET /api/admin/assign?date=` — люди, которых этот
руководитель вправе распределять, с их записями на дату (`items [{user_id, name, username, shift_id, status, start_time,
end_time, volume, location, trainee, assignable}]`), и точки (`points` с `bonus_today` — надбавка, действующая в этот день
недели, — и загрузкой `taken`; 11.12: ещё `capacity_today` — лимит этого дня недели или общий, `null` — без лимита — и
`rating` — оценка в силе на этот день; в ответе `auto_rating`); `POST /api/admin/assign {user_id, date, location}` — «Назначить» (`location: null` — снять
точку), ответ `{shift_id, location, changed}`; отказы 403 `forbidden` (не своего человека), 409 `past_date`/`day_off`/
`cancelled`/`point_full`, 422 `unknown_point`; `POST /api/admin/assign/notice {date, html, mode: all|point, signed, user_ids?}` —
(01.12: `user_ids` — «тестовая рассылка», отправить только выбранным; тексты те же, что в боевой отправке) —
«Отправить график», ответ `{broadcast, repeated}` ([[16 - Рассылки]]).

01.12: командные лимиты — `GET /api/admin/limit-requests?status=` (владелец/админ, право `settings`; карточки
с `name, limit, reserved, available, decided_by_name`), `POST /api/admin/limit-requests/{id}/decide`
`{approve, reason?, idempotency_key}` (атомарно, только pending; повтор — `changed: false`). Настройки лимитов —
обычный `PATCH /api/admin/settings` (`team_limits_enabled`, `team_daily_limit`, `team_limit_days`,
`team_limits_show_remaining`). Счётчик `limit_requests` в `GET /api/admin/pending`.

## Админ: деньги

`GET /api/admin/finances(/summary)` · `POST /api/admin/finances` · `POST /api/admin/finances/{tx}/decide|cancel|forgive|amount` ·
`POST /api/admin/finances/pay-all` · `POST /api/admin/finances/pieces` (вычет в штуках; 18.11 — ставка сотрудника
личная/общая базовая, части тренера и инструктора) ·
выплаты `POST /api/admin/payouts/preview` (18.11: `manual: true` + `amounts` + `included` — ручные суммы; без них —
легаси-авторасчёт; 19.11: в ручном режиме `pieces_pay` = введённой сумме, `lazy_units` = 0 — копилка не режет сумму;
24.11: каждая строка несёт `open_debts [{id, type, amount, pieces, event_date}]` — активные вычеты и штрафы человека
старыми первыми, мастер вычитает их из вписанной суммы живьём; 30.11: `show_blocked: bool` — показать заблокированных
в списке, по умолчанию `false`; строка несёт `blocked: bool`), `POST /api/admin/payouts` (choices с `amount`; отмеченный
заблокированный принимается — сервер включает заблокированных в расчёт фиксации, в выплату идут только отмеченные;
08.12: `notify`/`notify_all` (оба по умолчанию `true`) — после успешной фиксации создаётся рассылка-уведомление
с подписью «от администратора» и периодом выплаты, `payout_batches.notify_broadcast_id`; повтор с тем же ключом
уведомление не дублирует),
`GET /api/admin/payouts(/{id})` (в списке — флаг `ocr`),
`POST /api/admin/payouts/{id}/edit|annul|excel` · `POST /api/admin/lazy-pool/reset` (18.11: обнулить копилки налога на лень) ·
`GET /api/admin/lazy-history?user_id=` (10.12: дни отбираются по правилу своего дня — v2 «ниже порога ИЛИ запроса»,
в строках `tolerance` — допуск выдачи команды этого дня, у старых дней 0; копилка — `payouts.lazy_pool` с границей
`raw:lazy_rule_v2_since`, допуск `lazy_day_tolerance` меняется `PATCH /api/admin/settings`, право `money`) ·
`POST /api/admin/payouts/parse-photo?network_id=` (18.11: raw-картинка ведомости → строки с сопоставлением; 409 `ocr_not_configured`) ·
продуктовые выплаты `POST /api/admin/alice/payout/preview|commit`.

## Админ: финансы владельца (11.12, ТЗ финансовой системы — [[28 - Финансы владельца]])

Префикс `/api/admin/finance`, право `finance` — **только владелец** (грантом не выдаётся; грант `finance`
игнорируется даже при прямой записи в `user_grants`). **Чтение всегда возвращает настоящие данные**, в каждом
списке поле `enabled`; изменяющие при выключенной системе — 409 `finance_disabled` + `idempotency_key` (кроме настроек).
**Контракт списков** (правки 11.12): `limit` (по умолчанию 50, максимум 200 — большее обрезается), `offset`
(по умолчанию 0), ответ `{"items": [...], "total": N, "enabled": true|false}`, `total` — по всем строкам фильтра;
суммы (`sums`) — по всем строкам фильтра, не по странице; у задач `status=open` — открытые (pending+partial+check).
**Ключ идемпотентности, занятый другим действием** (фонда или чужого модуля), — 409 `idempotency_key_reused`.

- `GET /api/admin/finance` — сводка (enabled, modules, split, balances, expected, reserve_target/progress,
  big_expense, month `{in, out, refunds, in_year}` — refunds с этапа 5, last_reconciliation, recent_ops, open_tasks).
- `GET /api/admin/finance/analytics?date_from=&date_to=` — аналитика за период одним ответом (этап 5,
  [[28 - Финансы владельца]]): enabled, range `{from, to, days, step}` (day ≤ 92 дней / week ≤ 3 лет / month),
  balances `{opening, closing, current}`, inflow `{total, count, by_source, by_category, series}`, expenses
  `{total, count, refunds, net, planned, by_category, by_subcategory, series}`, dynamics, split `{current, actual}`,
  reserve `{target, balance, progress, avg_monthly_expense}`, subscriptions/collections `[{id, title, amount}]`,
  expected `{tasks, queued, total, by_source, not_yet_withheld}`, previous `{inflow, expenses, refunds}`,
  reconciliation `{last, count, diff}`, corrections. Период включительный; конец раньше начала или разрыв
  больше 10 лет — 422 `bad_range`; выключенный модуль/система — 200 `{"enabled": false}`.
- `GET/PATCH …/settings` — 13 ключей `finance_*` (PATCH работает и при выключенной системе; модуль не включить
  при выключенной системе — 422 `finance_module_requires_system`). Режимы `finance_lazy_mode`
  (`withheld|full`) и `finance_referral_mode` (`each|after_both`) — с проверкой значения (422 `bad_value`).
  Включение системы или модулей начисления запускает догон сверки (`fund.sync_events`, scope None).
  Общий `PATCH /api/admin/settings` ключи `finance_*` не принимает (422 `finance_settings_elsewhere`),
  не-владельцу в GET они не показываются.
- `GET/POST …/sources`, `PATCH/DELETE …/sources/{id}` — источники (custom создаёт владелец; встроенному — только
  его поле; архив custom без ссылок, иначе 409 `in_use`).
- `GET/POST …/split` — распределение (сумма 100, иначе 422 `bad_split`; новая версия — только будущие взносы).
- `GET …/tasks?status=&limit=&offset=`, `POST …/tasks`, `GET …/tasks/{id}`, `POST …/tasks/{id}/pay|annul|check`, `POST …/tasks/merge` —
  задачи пополнения («Деньги внесены»: 422 `too_much` сверх остатка открытой, `task_closed` у закрытой; объединение
  2+ без взносов, иначе 422 `has_payments`). Статус задачи пересчитывается единой функцией при любом изменении
  суммы/взносов (detail всегда свежий; пустая открытая задача без взносов закрывается сама); `left` закрытых задач — 0.
  **`POST …/tasks/{id}/check`** (этап 2, тело `{idempotency_key}`) — «Проверено: внесённое остаётся в фонде»:
  у живых начислений с `excess > 0` excess обнуляется, статус `filled`, аудит `task_checked`; задача `full`/`partial`.
  Не-`check` задача — 422 `not_check`. Задача (список и карточка) несёт `excess` — сумму по живым начислениям.
- `GET …/accruals?status=&kind=&task_id=&limit=&offset=`, `POST …/accruals` (place queue/task), `POST …/accruals/{id}/void|adjust`
  (adjust не меньше внесённого — 422 `below_paid`; задача может закрыться — история и аудит). Начисление несёт
  `excess` (внесено больше ожидаемого после изменения выплаты, этап 2); автоматические начисления создаёт сверка
  `fund.sync_events` — ключи `lazy:<выплата>:<сотрудник>`, `fine:<штраф>:<выплата|manual>`, `referral:<заявка>:<этап>`.
- `GET …/ops?kind=&category=&source_id=&task_id=&expense_id=&from=&to=&limit=&offset=` — журнал (sums по всем строкам);
  `POST …/ops/{id}/correct` — корректировка (422 `comment_required`/`bad_delta`).
- `GET …/expenses?status=&category=&subcategory_id=&q=&hidden=&from=&to=&limit=&offset=`, `POST …/expenses`, `GET/PATCH …/expenses/{id}`,
  `POST …/expenses/{id}/post|annul|restore|refund|hide`, `POST …/expenses/{id}/media` (сырое фото; проверки до приёма,
  только draft/planned), `DELETE …/expenses/{id}/media/{index}` (только draft/planned).
- `GET/POST …/subcategories`, `PATCH/DELETE …/subcategories/{id}` — подкатегории (удаление — в архив).
- `GET/POST …/reconciliations` — сверка (баланс не меняет); `GET …/audit?action=&entity=&entity_id=&limit=&offset=` — аудит.
- `POST …/export` — Excel владельцу в Telegram (kind ops/expenses/tasks/audit/report, from/to) → `{"ok": true}`;
  каждая выгрузка пишет строку аудита `export` с видом и периодом. `report` (этап 5) — книга по данным
  `fund.analytics` за тот же период (листы: Сводка, Поступления по источникам, Расходы, Динамика, Ожидаемое
  и фактическое, Подписки и сборы); обе даты обязательны (иначе 422 `bad_range`), выключенный модуль —
  409 `analytics_disabled`, выключенная система — 409 `finance_disabled`; имя файла `fund_report_…`.
- Денежные поля тел — строгие целые (`StrictInt`): `true`, `"5"`, `1.0`, `1e3` → 422 до логики.
- `GET /api/media/fund-expense/{id}/{index}?exp=&sig=` — фото чека: подписанная ссылка + только владелец.

**Поведение маршрутов выплат после действия (этап 2):** `POST /api/admin/payouts`, `…/{id}/edit`, `…/{id}/annul`
после основной транзакции запускают сверку фонда `fund.sync_events(conn, notifier, {"batch": id})`;
`POST /api/admin/finances/pay-all` — `{"user": id}`; `POST /api/admin/onboarding/{app_id}/stage` и
`…/internship-units` — `{"application": id}`. Вызов отдельный, в `try/except` (ошибка сверки не меняет ответ
маршрута); повторный запрос с тем же ключом сверку не запускает. Расчёт выплаты не меняется.
`POST /api/admin/finances` принимает необязательный `customer_amount` («из них штраф заказчика», только
`type = fine`, целое 0…сумма штрафа, иначе 422 `bad_customer_amount`); `finance.public` отдаёт поле.
Подробно — [[28 - Финансы владельца]].

## Сборы (фонд, этап 3 — [[30 - Сборы и подписки]])

**Владелец** — префикс `/api/admin/finance/collections`, право `finance` (остальные роли — 403); изменяющие —
`idempotency_key`; выключенная система/модуль: чтение 200, изменения 409 `finance_disabled`/`collections_disabled`:
`GET ?status=&q=&limit=&offset=` (список с итогами; `status=open` — идущие и на паузе) · `POST` (создать: поля
сбора + обложка) · `GET/PATCH /{id}` (карточка: версии условий, участники, итоги, история; правка условий
поднимает версию) · `POST /{id}/media` (сырое фото, проверки до приёма), `DELETE /{id}/media/{index}` (индекс 1…) ·
`POST /{id}/pause|resume|close|annul` (close — `comment`, annul — `reason`, возвраты по `cancel_refund`) ·
`POST /{id}/participants` (`{user_id, amount}` — приглашение без обязательства) ·
`POST /{id}/participants/{pid}/approve|decline|remove` (remove — `{reason, refund}`).

**Сотрудник** — вход `current_user`: `GET /api/collections` (доступные + свои участия, у каждой `me`) ·
`GET /api/collections/{id}` (условия своей версии, `rules`, `me`, `can`, итоги; чужой не из состава — 404) ·
`POST /api/collections/{id}/join` (`{amount, version, idempotency_key}` — согласие создаёт вычет-обязательство;
при `approval=1` — заявка без обязательства; 409 `collection_closed`/`already_participant`/`collection_full`/
`terms_changed`, 422 `bad_amount`) · `POST /api/collections/{id}/leave` (409 `cancel_closed` по условиям версии) ·
`POST /api/collections/{id}/decline` · `GET /api/media/collection/{id}/{index}?exp=&sig=` (обложка 0, фото 1…;
подписанная ссылка + право смотреть сбор). В ответах сотрудника нет полей фонда.

`POST /api/admin/finances/{tx}/cancel` на обязательстве сбора дополнительно снимает участие (зацепка
`fund_collections.on_tx_cancelled`) и запускает сверку `{"user": id}`. `open_debts` мастера выплат несёт
`link_kind`/`link_id`. Начисления фонда сборов — ключ `collection:<tx_id>`, задача целевого сбора несёт
`category` (взнос одной строкой в этот бюджет); объединение задач с разными бюджетами — 422 `category_mismatch`.

## Подписки (фонд, этап 4 — [[30 - Сборы и подписки]])

**Владелец** — префикс `/api/admin/finance/subscriptions`, право `finance`; изменяющие — `idempotency_key`;
выключенная система/модуль: чтение 200, изменения 409 `finance_disabled`/`subscriptions_disabled`:
`GET ?status=&q=&limit=&offset=` (список со `stats`) · `POST` (создать: поля подписки + обложка; `fund_percent`
по умолчанию — процент источника «Подписки») · `GET/PATCH /{id}` (карточка: условия, версии, подключения
с текущим периодом `paid`/`left`, история; правка условий поднимает версию) · `POST /{id}/media`,
`DELETE /{id}/media/{index}` · `POST /{id}/pause|resume|close` (close — `reason`, живые периоды отменяются
с возвратами) · `POST /{id}/members` (`{user_id}` — приглашение без периода) ·
`POST /members/{id}/pause|resume` (pause — `reason` необязательна) · `POST /members/{id}/disconnect`
(`{reason, refund}`) · `POST /periods/{id}/confirm-payment` (только ручная оплата, ждущий период; оплатой
считается только подтверждение владельца) · `POST /periods/{id}/refund` (`{amount, reason}`, не больше
оплаченного минус возвращённого — 422 `too_much`) · `POST /periods/{id}/activate` (выдача услуги).

**Выдача услуги** — право `subscription_delivery` (`perms.can`, иначе 403 `forbidden`):
`GET /api/admin/subscription-delivery` (очередь `awaiting_activation`: `period_id`, `n`, `starts_at`, `ends_at`,
`user_id`, `name`, `subscription_title` — без денег) · `POST /api/admin/subscription-delivery/periods/{id}/activate`
(не зависит от выключателя модуля).

**Сотрудник** — вход `current_user`: `GET /api/subscriptions` (доступные + свои подключения, у каждой `me`) ·
`GET /api/subscriptions/{id}` (условия, `rules`, `me`, `can`; чужая не из состава — 404) ·
`POST /api/subscriptions/{id}/subscribe` (`{pay_method, version, idempotency_key}` — согласие создаёт подключение
и первый период; 409 `subscription_closed`/`already_subscribed`/`subscription_full`/`terms_changed`,
422 `bad_pay_method`) · `POST /api/subscriptions/members/{id}/accept` (`{pay_method}` — принять приглашение) ·
`POST /api/subscriptions/members/{id}/decline` · `POST /api/subscriptions/members/{id}/auto-renew` (`{on}`) ·
`POST /api/subscriptions/periods/{id}/mark-paid` (только отметка `claimed_paid_at`, не оплата) ·
`POST /api/subscriptions/periods/{id}/cancel` (отказ, возврат по условиям версии) ·
`GET /api/media/subscription/{id}/{index}?exp=&sig=` (обложка 0, фото 1…). В ответах сотрудника нет `fund_percent`,
статистики, версий и чужих подключений.

`POST /api/admin/finances/{tx}/cancel` на обязательстве подписки возвращает живой период в `awaiting_payment`
с льготным периодом `grace_days` (зацепка `fund_subscriptions.on_tx_cancelled`) и запускает сверку `{"user": id}`.
Зацепки сверки `{"subscription": id}` — после отказа, отключения, закрытия, возврата, подтверждения ручной оплаты;
после выплаты — `fund_subscriptions.after_payout`, затем сверка по выплате. Начисления фонда — ключ
`subscription:<period_id>`, процент периода; задачи обычные, без бюджета.

## Админ: цели, события, сети

`GET/POST /api/admin/events` возвращает ещё `pending` (заявки на проверку — с `elapsed_min` и `pace` результата) и
`prize_types`; карточка события несёт `can_manage`, `in_feed` и для выбранных людей `audience_people [{id, name}]`.
`GET/POST /api/admin/goals` · `PATCH /api/admin/goals/{id}` · `POST …/{id}/visibility|archive|delete|revoke|annul` ·
`GET/POST /api/admin/events` · `PATCH /api/admin/events/{id}` · `POST …/{id}/visibility|delete|cancel` ·
`POST /api/admin/events/{id}/raffle/invite|spin|bonus` (10.12, колесо удачи) ·
`POST /api/admin/event-entries/{id}/annul|review` · `GET/POST/PATCH /api/admin/networks(/{id})`.

**10.12, колесо удачи** — все три маршрута только для того, кто управляет событием (иначе 403); ключ `idempotency_key`
у каждого, повтор того же запроса ничего не повторяет:

| Маршрут | Тело | Что делает | Отказы |
|---|---|---|---|
| `POST /api/admin/events/{id}/raffle/invite` | `{idempotency_key}` | «Позвать на розыгрыш»: людям в колесе сообщение с кнопкой; если у события задан автозапуск — таймер `raffle_at` (ставится только первым вызовом) | 409 `not_finished` (заявки ещё не закрыты), `nobody` (до порога никто не дошёл), `already_invited` (снова раньше 10 минут) |
| `POST /api/admin/events/{id}/raffle/spin` | `{exclude_previous?, idempotency_key}` | крутить: `exclude_previous` не выбирает прежних победителей (выиграли все — колесо берёт всех); победитель — `secrets.choice`; две кнопки сразу дают один прокрут | 409 `not_invited` (никто не звал), `spinning` (колесо ещё крутится) |
| `POST /api/admin/events/{id}/raffle/bonus` | `{amount, idempotency_key}` | бонус победителю — журнал финансов, тип `bonus`, основание «Победа в колесе удачи — событие «…»» | 409 `no_winner`, `already_paid` (одному человеку — один бонус за событие); 422 `bad_amount`; 403 без права `bonus` на победителя |

Ответ invite/spin — `{event, changed}`; бонуса — `{event, tx, changed}`. Блок `raffle` события: `state` — `entries`
(заявки ещё принимаются) | `empty` | `ready` | `invited` | `spinning` | `done` | `closed`; `spins`, `spun_at`, `spin_s`
(8 с), `spin_ends_at`, `raffle_at`, `auto_min`, `invited_at`, `wheel`, `wheel_ids` (порядок секторов одинаков на всех
экранах), `winner`, `history[]`, `prize_paid`, `prize_amount`, `can_invite`, `can_spin`, `why`. **Пока колесо крутится,
победитель в тайне:** `history` без текущего прокрута, `prize_paid: false`, в таблице нет короны; само поле `winner` уходит —
по нему каждый экран наводит колесо на сектор победителя. Сообщение победителю в Telegram уходит, когда колесо
остановится. Тело создания/правки: `mode: raffle`, `target` — порог, `audience: [id…]` (до 200 человек, которыми
руководит создатель; либо сеть, либо выбранные люди — 422 `bad_audience`), `raffle_auto_min` (0 — только кнопкой; иначе
1–180 минут после «Позвать»). Колесо, которое уже крутилось, не перезапускается (409 `raffle_spun`) — событие можно
«Повторить» новым. События журнала: `EVENT_RAFFLE_INVITED`, `EVENT_RAFFLE_SPUN`, `EVENT_PRIZE_PAID`.

**10.12, дуэли ([[27 - Дуэли]])** — право `duels`; круг дуэлей — свои люди, у владельца/администратора и тумблера
«Дуэли — вся команда» — вся команда (`duels.can_manage`):

| Маршрут | Тело | Что делает | Отказы |
|---|---|---|---|
| `GET /api/admin/duels` | — | `{items}` — дуэли, которыми руководит смотрящий (открытые раньше, новые раньше, до 100); `{pending}` — результаты на проверке (`name`, `value`, `elapsed_min`, `photo_url`, `duel`, `duel_id`); `{events}` — события, к которым можно привязать новую дуэль | — |
| `POST /api/admin/duels` | `{title, user_a, user_b, source: entries\|report\|event, format: first\|most, stake_type: none\|fine\|transfer\|prize, stake_amount?, stake_text?, target?, starts_at?, ends_at?, event_id?, report_date?, description?, photo_file_id?, idempotency_key}` | вызов двум сотрудникам; обоим уходит сообщение с кнопкой. По заявкам — старт не раньше текущего времени, таймер от минуты до месяца; по отчёту — день не позже сегодня и не старше 30 дней, `ends_at` — «итог не позже»; по событию — времена берутся у события | 403 `forbidden` (без права; соперник не из своих людей; штраф без `fine_direct`/`fine_request`; перевод не владельцем/администратором); 422 `title_required`, `bad_source`, `bad_format`, `target_required` (для гонки), `bad_rival` (не сотрудник, руководитель, скрытый, один и тот же), `bad_range`, `bad_date`, `bad_stake`, `bad_amount`, `stake_text`, `not_eligible` (не участвует в событии); 409 `no_event` |
| `POST /api/admin/duel-entries/{id}/review` | `{approve, reason?, idempotency_key}` | подтвердить (засчитывается) или отклонить (причина обязательна) результат; подтверждённый результат, достигший цели гонки, завершает дуэль сразу — с итогом и ставкой | 409 `already_decided` («Уже решено: … — кто и когда»), `closed`; 422 `reason_required` |
| `POST /api/admin/duels/{id}/cancel` | `{reason?, idempotency_key}` | отменить, пока ждёт ответа или идёт: без результата и ставки, уведомление соперникам | 409 `closed` (уже завершена) |
| `POST /api/admin/duels/{id}/stake` | `{idempotency_key}` | «Начислить ставку» руками, когда она не начислилась сама (устроивший уволен или потерял право) | 409 `no_stake`, `already_paid`, `stake_failed` (всё ещё некому); 403 |

Ответ действий — `{duel}` или `{duel, changed}`. `GET /api/admin/pending`: ключ `duels_pending`. Каталог грантов
`GET /api/admin/grants-catalog`: `duels` («Дуэли — может устраивать»), `duels_all` («Дуэли — вся команда»), `all_people`
переименован в «События и цели — вся команда». События журнала: `DUEL_CREATED`, `DUEL_ACCEPTED`, `DUEL_DECLINED`,
`DUEL_CANCELLED`, `DUEL_ENTRY`, `DUEL_ENTRY_CONFIRMED`, `DUEL_ENTRY_REJECTED`, `DUEL_FINISHED`, `DUEL_STAKE`, `DUEL_TRANSFER`.

## Админ: онбординг и обучение

`GET /api/admin/onboarding` (18.11: у тренеров в `trainers` — `role` для приоритета в списке; 19.11: в анкетах
`priority` и `waiting {hours, text}` — «сколько ждёт» в «Ожидают рассмотрения»; в `done` заблокированные
не показываются и не считаются, скрытые (`hidden` в анкете) — только в блоке «Скрытые» на клиенте) ·
`GET /api/admin/onboarding/{app}/trainer-preview` ·
`POST /api/admin/onboarding/{app}/trainer|trainer-message|timer-reset|priority|hide|remind-referrer|training|reject|cancel-training|start-training|cancel-ack|return|contact|internship|stage|internship-units`
(`internship-units`, 18.11: `{units}` — правка зачёта стажировки владельцем; цель закрывает стажировку;
`priority`, 19.11: `{on}` — приоритетное обучение на любой анкете;
`hide`, 19.11: `{on}` — «Скрыть»/«Вернуть» завершённой анкеты, только `done`, иначе 409 `bad_status`) ·
`POST /api/admin/training-requests/{id}/decide` · тренер: `GET /api/training`, `POST /api/training/{app}/request|confirm|schedule|cancel|finish`.
**10.12:** `start-training` открывает доступ к приложению И сразу начинает стажировку (`training.start` →
`recruiting._internship_begin`, одна транзакция; кандидату уходит приветствие стажировки); одобрение запроса `start`
делает то же. `internship` — ручной запуск для легаси-стадии «Обучение начато» (доступ выдан до 10.12, стажировка нет);
kind запроса `internship` остался для уже висящих запросов — тренерская кнопка убрана.

Аналитика (10.12): `GET/POST /api/admin/analytics/requests?from=&to=` — «Запрошено/Выдано/Недобор» за период
(запрос автоматом из смен; POST `{date_from, date_to, issued, idempotency_key}` сохраняет выдачу, 422 `bad_issued`;
сфера: 0 — вся команда, иначе сеть актёра) · `POST /api/admin/team/{id}/analytics-exempt` `{on, idempotency_key}`
(право `work_status`, себе — можно) — «Не включать в аналитику»: человек вне списка людей, итогов и экспорта.
Подробно — [[25 - Аналитика сотрудников]].

## Админ: Алиса/Плюс, методички, рассылки, настройки

Алиса: `GET /api/admin/alice(/queue|/qr|/queries|/stats)` · `POST /api/admin/alice/{task}/decide|retry|delete` ·
`POST /api/admin/alice/qr`, `PUT/PATCH /api/admin/alice/qr/{id}`, `POST …/assign`, `GET …/history`, `PUT /api/admin/alice/queries`.
Методички: `GET/POST /api/admin/manuals`, `GET/PATCH/POST /api/admin/manuals/{id}(/delete|/sections|/upload|/document)`.
Рассылки: `GET/POST /api/admin/broadcasts` (18.11: в `people` — флаги `shift_today`/`shift_tomorrow`, аудитории
`shift_today`/`shift_tomorrow` валидны и в `POST`; 19.11: в POST — `ack_deadline_min` (5 мин…30 дней, включает
`require_ack`) и `ack_fine_units` (1…1000, None — без штрафа); в списке — `ack_deadline_at`, `fined`),
`GET /api/admin/broadcasts/{id}` (в `items` — `fined_at`), `GET /api/media/broadcast/{id}`,
`POST …/{id}/remind`, `POST …/{id}/retry` (08.12: исходный текст только недоставленным, без дублей доставленным),
`POST /api/admin/broadcasts/test`, шаблоны `/api/admin/broadcast-templates` (24.11: `?kind=broadcast|assign`
и `kind` в теле POST — тексты рассылок или тексты «Отправить график»; право по виду — `broadcast_network` / `assign_points`).

**11.12, опросы ([[29 - Опросы]]).** `POST /api/admin/broadcasts` с полем `poll` (PollDraft: `question`, `description`,
`options[{text,correct}]`, `multiple`/`show_names`/`allow_suggest`/`allow_change`/`random_order`/`quiz`, `deadline_min`
(null|30|60|180|360|1440) **или** `deadline_value`+`deadline_unit` (sec/min/hour/day), `reward_type`/`reward_amount`/
`reward_text`/`penalty_type`/`penalty_amount` (награды викторины), `idempotency_key`) — создаёт опрос+рассылку атомарно
и шлёт с кнопкой «📊 Пройти опрос»; ответ `{broadcast, poll}` (без `poll` — прежний путь рассылки). Право
`broadcast_network` (fence сети/`broadcast_all`).
`GET /api/admin/broadcasts/{id}/poll` → `{poll, window}` полные итоги + `non_voters` (fence квитанций: `broadcast_all`
или автор); `PATCH /api/admin/broadcasts/{id}/poll` `{version, …поля, idempotency_key}` → `{poll, changed}` (правка;
варианты/тип заблокированы после первого голоса — 409 `has_votes`, устаревшая версия — 409 `stale`);
`POST …/poll/close` `{key}` → `{poll, changed}` (закрыть, разослать итоги и награды);
`POST …/poll/visibility` `{hidden, key}`, `POST …/poll/delete` `{key}` → `{poll, changed, messages}`,
`POST …/poll/remind` `{user_ids?, key}` → `{sent}` (напоминание не проголосовавшим).
`POST /api/admin/broadcasts/{id}/edit` `{html, media_file_id?, media_kind?, key}` / `…/delete-sent` `{key}` → `{broadcast, changed, messages}`
(правка/удаление отправленного у всех получателей; окно удаления 48 ч).
`GET /api/admin/broadcasts/{id}` (квитанции) — блок `poll`, `window {delete_until, can_delete, can_edit}`, полный
список получателей `items`; в списке `GET /api/admin/broadcasts` — `poll_id`, `poll_status`, `poll_voted`,
`poll_deadline_at`. `POST /api/admin/broadcasts/test` — `poll_question`/`poll_description`
(превью себе, кнопка id 0). Участник (`current_user`, только доставленные): `GET /api/polls` → `{items:[Poll]}`,
`GET /api/polls/{id}` → `{poll}` (404 не доставлен), `POST /api/polls/{id}/vote` `{option_ids[], idempotency_key}` →
`{poll, changed}`, `POST /api/polls/{id}/suggest` `{text, idempotency_key}` → `{poll, changed}`. `GET /api/me`: поле
`polls` — сколько опросов у человека (третья часть вкладки «События»). Коды: `question_required`/`bad_options`/
`duplicate_option`/`bad_correct`/`bad_deadline`/`bad_media`/`no_recipients` (422), `forbidden`/`no_suggest` (403),
`not_found` (404), `closed`/`already_voted`/`suggest_limit`/`options_limit` (409). Итоги в `Poll.results` — только
после своего голоса/при закрытии/автору; имена при `show_names` (автору всегда); `correct` при закрытии (автору всегда).
Настройки: `GET/PATCH /api/admin/settings` · `GET/POST/PATCH /api/admin/reasons(/{id})` · `GET/PUT /api/admin/texts/{key}` ·
`GET/PUT/DELETE /api/admin/header-title` (10.12: в ответе `image_url` — картинка шапки или null) ·
`POST /api/admin/header-image` (raw-тело картинки, PNG/JPEG/WebP до 5 МБ; 413 `too_large`, 415 `bad_image`) ·
`DELETE /api/admin/header-image` · `GET /api/media/header?v=…` (хотфикс 10.12: стабильный URL, `v` — 8 знаков sha256(file_id), сверяется с текущим; замена картинки меняет URL, старая ссылка — 403; кэш `public, max-age=31536000, immutable` — холодное открытие берёт шапку из кэша браузера; подпись exp не нужна, картинка общая для всех) ·
`GET/PUT/DELETE /api/admin/global-link` · `GET /api/reasons` · `POST /api/admin/media(/video)`.
Публичное: `GET /api/call?tel=+7…&name=…` (10.12: страница звонка для клиентов, которые глотают tel:-нажатие, —
большая кнопка «Позвонить» (Safari разрешает tel: только по явному нажатию) + автопереход для других браузеров;
номер — только `+` и 7–15 цифр, иначе 422 `bad_phone`; `no-store`. 11.12: необязательный `name` — имя человека
на странице (экранируется, ≤ 80 знаков, аватар с инициалами); оформление в стиле Telegram — карточка, синяя кнопка,
тёмная тема по системе; кнопка «← Вернуться в Telegram» — ссылка `tg://`, Safari открывает приложение).
Счётчики: `GET /api/admin/pending` (18.11: ключ `no_network` — сотрудники без сети, для владельца/админов). Экспорт: `POST /api/admin/export`.

> [!note] Новые эндпоинты — дописать в эту таблицу (регламент [[00 - Регламент документации]]).

## LADDER (01.12, этап 1 — [[24 - LADDER (статусы, LP, достижения)]])

Сотрудник: `GET /api/ladder/me` (статус, lp {total, protected, bonus}, требования следующего статуса, неделя,
предупреждения, исключения месяца, pending-рекомендации; **16.12**: `statuses` — каталог всех статусов
{status, norm, min_activity, min_total, protected, quality_max, opens_instructor}, `instructor_from`,
`instructor_request`, `can_apply_instructor`, `is_employee`) · `GET /api/ladder/me/history?period=week|month|all`
(статистика {awarded, deducted, net} + свои операции) · `GET /api/ladder/me/status-history` (без скрытых записей) ·
**16.12 (ТЗ заказчика)**: `POST /api/ladder/instructor-request` `{idempotency_key}` — заявка на инструкторство
(только сотрудник, статус не ниже `ladder_instructor_from`, одна живая: 409 `status_low` / `bad_role` / `pending`) ·
`POST /api/ladder/instructor-request/cancel` — отозвать свою pending (409 `no_pending`) ·
`GET /api/admin/instructor-requests` и `POST /api/admin/instructor-requests/{id}/decide` `{approve, reason?, idempotency_key}` —
только владелец (право `roles`); принятие назначает роль инструктора существующим `svc.set_role`, повторное решение — 409 `already_decided`;
счётчик `instructor_requests` в `GET /api/admin/pending` ·
`GET /api/ladder/leaderboard` (место/статус/LP/недельная динамика; имя — «Имя Ф.» для всех смотрящих (08.12);
при защите не-стаффу без идентификаторов, при `ladder_hide_names` — анонимные имена; в каждой строке `mine` —
строка самого смотрящего, 09.12, есть и при защите — идентификаторов не отдаёт). 10.12: параметр `?network=true` —
рейтинг «моя сеть»: только сеть смотрящего (его строка всегда есть), места считаются внутри сети, `week_delta`
всегда `null` (снимок прошлой недели хранит общие места), в ответе `network {id, name}`; `network: null`, если у
человека нет сети (общий рейтинг), `can_network` — есть ли у него сеть ([[24 - LADDER (статусы, LP, достижения)]]).
Админ: `GET /api/admin/ladder` (право `ladder`; обзор людей) · `GET /api/admin/ladder/recommendations?status=` ·
`POST /api/admin/ladder/recommendations/{id}/decide` `{approve, target_status?, reason?, idempotency_key}`
(повышение — на предложенный статус, 409 `lp_insufficient`; понижение — целевой ниже текущего) ·
`POST /api/admin/ladder/{uid}/exception` `{week_start, kind: excused|no_tasks, reason, key}` (409 `quota_exceeded`) ·
`POST /api/admin/ladder/ocr-photo` `{photos: [{data: base64, mime}], network_id?}` (10.12: 1–3 скриншота качества →
строки с сопоставлением, ничего не пишется; 409 `ocr_not_configured`) · `POST /api/admin/ladder/week-source`
`{week_start, rows: [{user_id, published, quality_dev?}], key}` (10.12: объём недели = опубликовано, качество = отклонения) ·
`POST /api/admin/ladder/{uid}/status` `{status, reason?, key}` и `POST /api/admin/ladder/{uid}/lp` `{total, reason?, key}`
(**owner**, ручной режим; 422 `protected_floor`) · `POST /api/admin/ladder/{uid}/lp-op`
`{kind: award|deduct, template_id?, category?, amount, reason, comment?, recommended?, key}` (право `lp`/грант `lp_manage`;
422 `bad_amount`/`nothing_to_deduct`) · `POST /api/admin/lp/{tx}/annul` `{reason?, key}` ·
`GET /api/admin/lp?user_id=&period=&kind=` (видимость по `lp`, `lp_manage` — только своя) ·
`GET /api/admin/lp-recommendations?user_id=&week=` (подсказка) · `GET/POST/PATCH/DELETE /api/admin/lp-templates(/{id})`
(**owner**) · `GET /api/admin/ladder/{uid}/status-history` · `POST /api/admin/ladder/{uid}/hide-history/{hid}` `{on, key}` ·
`POST /api/admin/ladder/{uid}/delete-history/{hid}` `{key}` (**owner**, 11.12: удаление записи истории статусов —
чистка тестовых присвоений; текущий статус человека не меняется, событие `LADDER_HISTORY_DELETED`).
Достижения (этап 4): `GET /api/ladder/me/achievements` (каталог с прогрессом, секретные — заглушка, **уникальные
неполученные скрыты вовсе**; порядок: видимые по возрастанию редкости, секретные-заглушки внизу — 11.12; рекорды) ·
`GET/POST/PATCH/DELETE /api/admin/achievements(/{id})` (**owner**, каталог; тело `AchievementBody` в т.ч. `secret`,
`unique` (11.12), `reward`; смена условия → версия; **смена `reward.lp` сверяет награду у уже выданных в обе стороны** —
доначисление/вычет разницы, вычет только бонусных — 11.12) ·
`GET /api/admin/achievement-claims?status=` · `POST /api/admin/achievement-claims` `{achievement_id, user_id, reason, key}`
(ручная заявка, только manual-достижения) · `POST /api/admin/achievement-claims/{id}/decide` `{approve, reason?, key}`
(409 `condition_not_met`; награда LP — ручная операция) · `POST /api/admin/achievement-claims/{id}/revoke` `{key}`
(10.12: отзыв выданного, 409 `not_confirmed`; награда LP списывается из бонусных) ·
`GET /api/ladder/user/{id}/achievements` (10.12: подтверждённые достижения человека для шторки из рейтинга;
хотфикс 10.12: открыт и при защите лидерборда — защита закрывает Telegram-переход, а не просмотр достижений;
при `hide_names` имя анонимное «Сотрудник №N») · `GET /api/media/achievement/{id}?exp&sig`
(своя картинка достижения, кэш 5 мин). Счётчик `pending`: `achievement_claims`.
`GET /api/me`: `ladder_enabled`; `public_user`: `ladder_status`, `lp_total`. Счётчики `pending`: `ladder_promotions`,
`ladder_demotions`. Лидерборд и достижения — этапы 3–4.

## История изменений

- 2026-12-12 (этап 5 фонда) — `GET /api/admin/finance/analytics` (один ответ со всеми блоками, шаг ряда, честные null, 422 bad_range, выключенный модуль — enabled:false), вид выгрузки `report` (6 листов по тому же расчёту, 409 analytics_disabled), `month.refunds` в сводке — [[28 - Финансы владельца]].
- 2026-12-12 (этап 4 фонда) — раздел «Подписки»: маршруты владельца `/api/admin/finance/subscriptions*`, выдачи `/api/admin/subscription-delivery*` (право `subscription_delivery`, без денег) и сотрудника `/api/subscriptions*`, медиа подписок, зацепка аннулирования обязательства и сверки — [[30 - Сборы и подписки]].
- 2026-12-12 (этап 3 фонда) — раздел «Сборы»: маршруты владельца `/api/admin/finance/collections*` и сотрудника `/api/collections*`, медиа сборов, коды ошибок, зацепка аннулирования обязательства и сверка — [[30 - Сборы и подписки]].
- 2026-12-12 (этап 2 фонда) — `POST …/tasks/{id}/check` (закрытие «требует проверки», 422 `not_check`), поля `excess` у начисления и задачи, `status=open` включает check, 13 ключей настроек с режимами `finance_lazy_mode`/`finance_referral_mode` (422 `bad_value`), `customer_amount` в `POST /api/admin/finances` (422 `bad_customer_amount`), зацепки сверки после выплат/погашения/этапов и догон при включении настроек — [[28 - Финансы владельца]].

- 2026-12-11 (хотфикс правки) — `POST /admin/broadcasts/{id}/edit` принимает `media_file_id`/`media_kind` (заменить/добавить/убрать вложение при правке отправленного); статусы прочтения в квитанциях честные (`read_at` только по «Ознакомился»/ответу) — [[16 - Рассылки]].

- 2026-12-11 (доработки опросов, миграция 81) — `PATCH /admin/broadcasts/{id}/poll` (правка, version/has_votes/stale), `POST …/poll/visibility|delete|remind`, `POST /admin/broadcasts/{id}/edit|delete-sent` (правка/удаление отправленного, окно 48 ч); PollDraft += кастомный срок (`deadline_value`/`deadline_unit`) и награды викторины (`reward_*`/`penalty_*`); квитанции и `/poll` несут `window` и `non_voters` — [[29 - Опросы]].
- 2026-12-11 (вторая машина, этап 2 ТЗ финансовой системы) — путь в описании `contacts_reminder` приведён к новым группам
  «Настроек» («Настройки → Тексты и шаблоны → Тексты сообщений»); маршруты не менялись — [[22 - Настройки приложения]].
- 2026-12-11 (миграция 80) — достижения: `AchievementBody.unique` (уникальное скрыто полностью до получения); смена `reward.lp` в `PATCH /admin/achievements/{id}` сверяет награду у уже выданных в обе стороны (доначисление/вычет разницы, вычет только бонусных); `GET /ladder/me/achievements` — уникальные неполученные скрыты, каталог по возрастанию редкости (секретные-заглушки внизу) — [[24 - LADDER (статусы, LP, достижения)]].

- 2026-12-11 (хотфикс) — `POST /api/admin/ladder/{uid}/delete-history/{hid}` `{key}` (только владелец): удаление записи истории статусов (чистка тестовых присвоений, чтобы условие «достигнут статус» перестало выполняться); текущий статус человека не меняется — [[24 - LADDER (статусы, LP, достижения)]].

- 2026-12-11 — опросы в рассылке: `POST /api/admin/broadcasts` с `poll`, `GET/POST /api/admin/broadcasts/{id}/poll[/close]`, блок `poll` в квитанциях и `poll_*` в списке, превью в `test`; участнику `GET /api/polls`, `GET /api/polls/{id}`, `POST …/vote`, `POST …/suggest`; `GET /api/me` → `polls` — [[29 - Опросы]].
- 2026-12-11 (вторая нейронка, правки после проверки, «Финансы владельца») — контракт списков (limit 50/макс 200,
  offset, total, enabled, status=open), новый код `idempotency_key_reused` (чужой ключ — 409), чтение при выключенной
  системе всегда настоящее, строгие целые в телах, экспорт со строкой аудита, фото чека — проверки до приёма —
  [[28 - Финансы владельца]].
- 2026-12-11 — `POST /api/admin/team/{uid}/limits-history` — тумблер «Показывать объём прошлых дней» (`users.limits_history`, миграция 78, право `work_status`, себе — можно); `public_user.limits_history`; `GET /api/schedule/week` → `limits.show_history` и `limit`/`done` прошедших дней при включённом тумбле (даже при `show_numbers=false`).
- 2026-12-11 (вторая нейронка, «Финансы владельца») — новый раздел `/api/admin/finance/*` (право `finance` только
  владельца) и `/api/media/fund-expense/{id}/{index}`: сводка, настройки, источники, распределение, начисления,
  задачи пополнения, журнал, корректировки, расходы с возвратами и фото чеков, подкатегории, сверки, аудит,
  Excel-экспорт — [[28 - Финансы владельца]].
- 2026-12-11 (вторая машина, точки) — `GET /api/admin/points` отвечает `{items, auto_rating}` с карточкой точки
  (`created_days, outings_30, people_30, rank_30, rating, auto, effective, hints, facts`, `capacity_days`); `rating` / `capacity_days`
  в `POST` и `PATCH`; новый `GET /api/admin/points/{id}/stats`; `capacity_today`, `rating`, `auto_rating` в
  `GET /api/admin/assign`; `points_limit` в `days[]` недели ([[04 - Смены и график]]).
- 2026-12-11 (вторая машина, «Дуэль») — сотруднику: `GET /api/duels`, `GET /api/duels/{id}`,
  `POST /api/duels/{id}/accept|decline|entries`, `GET /api/media/duel/{id}`, `GET /api/media/duel_entry/{id}`, поле `duels`
  в `GET /api/me`; руководителю: `GET/POST /api/admin/duels`, `POST /api/admin/duel-entries/{id}/review`,
  `POST /api/admin/duels/{id}/cancel|stake`, ключ `duels_pending`; карточка дуэли (`duels.view`) — [[27 - Дуэли]].
- 2026-12-10 (вечер, налог v2) — `lazy-history`: дни по правилу своего дня (v2 — ниже порога ИЛИ запроса), поле
  `tolerance`; настройка `lazy_day_tolerance` (percent 0–100, по умолчанию 5, право `money`) в `PATCH /admin/settings`;
  копилка считается с границей `raw:lazy_rule_v2_since` (миграция 73) — [[06 - Финансы, ставки и вычеты]].
- 2026-12-10 (вторая машина) — события: третий вид `raffle` («Колесо удачи»), состав `audience` и `raffle_auto_min`
  в теле события; `POST /api/admin/events/{id}/raffle/invite|spin|bonus`; блок `raffle` и новые поля `leaderboard`/`my`
  (`elapsed_min`, `pace`, `participants`, `summary`, `server_now`, `audience`); пока колесо крутится, победитель не выдаётся
  ([[14 - Цели и события]]).
- 2026-12-10 (вторая машина, норма выходов) — `GET /api/schedule/week`: поле `norm` — индикатор «Норма выходов»
  (`required, done, left, days_left, state, personal` или `null`), считается по правилу понедельничной проверки.
- 2026-12-10 (вторая машина, упрощения) — `GET /api/schedule/week`: поле `last_shift` (шаблон новой записи «как в прошлый
  раз»); `GET /api/ladder/leaderboard?network=true` — рейтинг своей сети, в ответе `network` и `can_network`.
- 2026-12-10 (вторая машина, деньги) — изменение штрафа или суммы окончательной отмены, которые уже удержаны выплатой или
  погашены, — 409 `fine_taken` с подсказкой; `payouts.edit`/`annul` возвращают факту сниженное выплатой значение и приводят
  его к новой оплаченной сумме (`FACT_RESTORED_BY_PAYOUT`), события `TX_PARTIAL` (съеденная выплатой часть долга) и
  `LOCATION_BONUS_WITHDRAWN` (надбавка снята при возврате отчёта на доработку или штрафе) — [[06 - Финансы, ставки и вычеты]], [[07 - Выплаты и реквизиты]].
- 2026-12-10 (вторая машина, контакты и «Обзвон») — новые маршруты `GET/POST /api/me/contacts`, `GET/PUT /api/admin/users/{uid}/contacts`,
  `GET /api/admin/call-list`, `POST /api/admin/call-list/{uid}/call|result|schedule|ask-number`, `GET /api/admin/call-list/{uid}/history`;
  `GET /api/admin/team` читает состояния, анкеты и доступ к обучению одним проходом по команде; `GET /api/admin/profile-requests`
  доступен и держателю `contacts`.
- 2026-12-10 (ночь) — `GET /api/me`: поле `festive_theme` — включён ли «новогодний» тумблер владельца (настройка
  `festive_theme`, снег поверх экранов приложения).
- 2026-12-10 (ночь) — `GET /api/ladder/leaderboard`: в каждой строке поле `mine` (строка самого смотрящего).
- 2026-12-09 — `POST /api/admin/team/{uid}/assign-exempt` — тумблер «Не показывать в распределении» (`users.assign_exempt`, миграция 63); `public_user.assign_exempt`.
- 2026-12-09 — `POST /api/admin/team/{uid}/rating-exempt` — тумблер «Не учитывать в рейтинге» (`users.rating_exempt`, миграция 64); `public_user.rating_exempt`; скрытые исключены из `ladder.overview`.
- 2026-12-09 — `POST /api/admin/payouts/preview`: штуки ручной выплаты (`entered_units`, командный объём) считаются от суммы после вычета долгов этой выплаты, округление вниз; штраф в единицах после выплаты создаёт связанный вычет тренеру/инструктору — [[06 - Финансы, ставки и вычеты]].
- 2026-12-09 — `POST /api/admin/lazy-pool/reset-user` `{user_id, idempotency_key}` (право `money`) — точечный сброс копилки налога на лень, ответ `{since, user_id}`; `GET /api/admin/finances/summary` и `GET /api/admin/finances?user_id=` несут `lazy_pool` (в summary люди с копилкой присутствуют и без долгов).
- 2026-12-09 — `GET /api/admin/lazy-history?user_id=` (право `money`) — история налога на лень с причинами `{user_id, threshold, pool, days[]}`; ручная выплата применяет налог первым (`pieces_pay` после налога, `lazy_units` списывается), `entered_units` — целые штуки из суммы; строки preview несут `network_id/instructor_id` для группировки.
- 2026-12-09 — аналитика: `person.underwork` `{days, shortfall, items[]}` и `team.people[].underwork_days` — недоработки при полном объёме (выдано команде ≥ запрошенного, факт < личного запроса); лист «Недоработки» в Excel-экспорте.
- 2026-12-09 — аналитика: `GET /api/admin/analytics/people|person|series|team|bounds|trends` (право `analytics`), `POST /api/admin/analytics/quality|export` (качество по неделям; Excel-экспорт анализа), series — динамика, team — команда/дни недели/проблемные, bounds — первые дни хранения, trends — тренд по неделям — [[25 - Аналитика сотрудников]].
- 2026-12-09 — у устаревшей подписи свой код: 401 `init_data_expired` (`InitDataError.reason`), остальное — как прежде, 401 `unauthorized`.
- 2026-12-09 — `POST /api/admin/shifts/{id}/review-fine` — штраф при проверке без закрытия отчёта (source `review_fine`).
- 2026-12-09 — `POST /api/admin/payouts`: `notify`/`notify_all`; `POST /api/admin/broadcasts/{id}/retry` — повтор недоставленных.
- 2026-12-01 — LADDER (этап 1): эндпоинты статусов/LP/рекомендаций/исключений/шаблонов, `ladder_enabled` в me,
  `ladder_status`/`lp_total` в user — [[24 - LADDER (статусы, LP, достижения)]].
- 2026-11-17 — страница создана по всем маршрутам коммита `78c73da`.
- 2026-11-18 — добавлен `POST /api/admin/team/{uid}/grants` (личные разрешения), поле `grants` в user.
- 2026-11-30 — гранты гранулярные: тело `{grants: {capability: bool}}`, ответ-список, `GET /admin/grants-catalog`;
  видимость списков по capability (`visible/visible_ids`), справочники людей/сетей и профиль — держателю любого гранта.
- 2026-11-18 — превью/коммит выплат: `manual`/`amounts`/`included`/`amount`; новый `POST /api/admin/lazy-pool/reset`.
- 2026-11-18 — добавлен `POST /api/admin/payouts/parse-photo` («Заполнить по фото»), флаг `ocr` в списке выплат.
- 2026-11-18 — `GET /api/admin/team`: держателю `money` приходит `lazy_pool` (копилка налога на лень, шт.).
- 2026-11-18 — `POST /api/admin/team/{uid}/work-status`: «Работаю» переключают только начальники; `PATCH /api/me/work-status`
  самим сотрудником — 403.
- 2026-11-18 — `POST /api/admin/onboarding/{app}/internship-units`; `GET /api/admin/pending`: `no_network`;
  `GET /api/admin/onboarding`: `role` в списке тренеров.
- 2026-11-18 — `GET /api/admin/broadcasts`: в `people` флаги `shift_today`/`shift_tomorrow`; аудитории `shift_today`/`shift_tomorrow` в `POST`.
- 2026-11-18 — `POST /api/admin/finances/pieces`: вычет всегда по базовой ставке сотрудника (личная/общая), в долю
  добавлен инструктор человека.
- 2026-11-18 — «Алиса»/«Яндекс Плюс» выключены (`products.PRODUCTS_ENABLED = False`): `/api/work*`, `/api/admin/alice*`,
  `/api/admin/team/{uid}/products` и продуктовые штрафы отвечают `409 products_disabled`; `GET /api/me` отдаёт
  `products_enabled`.
- 2026-11-19 — `POST /api/admin/broadcasts`: `ack_deadline_min`/`ack_fine_units` (срок отметки + автноштраф);
  `GET /api/admin/broadcasts(/​{id})`: `ack_deadline_at`, `fined`, `fined_at`.
- 2026-11-19 — `POST /api/register`: `priority`; `POST /api/admin/onboarding/{app}/priority` (`{on}`);
  в анкетах `priority` и `waiting`, `GET /api/me`: `application.priority`.
- 2026-11-19 — `POST /api/admin/team/{uid}/rates`: `fines_exempt` («без штрафов», миграция 49); ответ несёт
  `cleared {violations, no_shows}`; в людях `GET /api/admin/team` и `public_user` — `fines_exempt`.
- 2026-11-19 — `POST /api/admin/onboarding/{app}/hide` («Скрыть/Вернуть», миграция 50); в анкетах `hidden`;
  в `GET /api/admin/onboarding` вкладка `done` без заблокированных, счётчики вкладок — без скрытых и
  заблокированных; «Стажировки на проверку» (`GET /api/admin/pending`) не считает завершённые стажировки.
- 2026-11-19 — `POST /api/me/referrals/{app}/hide` (миграция 51, `applications.ref_hidden_at`); в
  `GET /api/me/referrals` у каждого — `hidden` и `bonuses [{stage, amount, paid, status}]`.
- 2026-11-19 — единый формат имён «Фамилия Имя О.»: `public_user` несёт `name` (сервер собирает из
  `last_name + first_name + инициал` — у анкетных «Имя Отчество» лежит в `first_name`, у старых — отчество в
  `middle_name`); анкеты (`GET /api/admin/onboarding`, «Ожидает согласования») и «Мои рефералы» отдают
  «Фамилия Имя О.» из сырого текста анкеты; все списки на `svc.full_name` — тот же формат.
- 2026-11-19 — `POST /api/admin/team/{uid}/hide` `{on}` (миграция 52): «Скрыть»/«Вернуть» заблокированного;
  `GET /api/admin/users` скрытых не отдаёт. Хотфикс выплат: в ручном режиме `pieces_pay` = введённой сумме,
  `lazy_units` = 0 — копилка налога на лень не режет ручную сумму и не списывается ею.
- 2026-11-24 — хотфикс выплат: в строках `POST /api/admin/payouts/preview` — `open_debts` (активные вычеты и
  штрафы, старыми первыми); мастер вычитает их из вписанной суммы живьём, без «Пересчитать».
- 2026-11-24 — «Надбавка за точку» и «Распределение по точкам»: `bonus` в точках (`GET /api/points`, `/api/admin/points`),
  `location_bonus` в карточке смены, `assign_points` в грантах, `pricing.point_locked` в `GET /api/me`, `location: null`
  в сменах; новые `GET/POST /api/admin/assign`, `POST /api/admin/assign/notice`; `kind` у шаблонов; `/api/admin/points`
  дописан в справочник (раньше не был описан).
- 2026-11-30 — мастер выплат: `show_blocked` в `POST /api/admin/payouts/preview` (показать заблокированных,
  по умолчанию `false`), `blocked` в строке; фиксация/правка принимают отмеченного заблокированного.
- 2026-12-01 — `POST /api/admin/team/{uid}/delete` (право `delete_accounts`): полное удаление аккаунта;
  `hide` работает для любого принятого (включая владельца владельцем), разблокировка скрытие не снимает;
  скрытые исключены из рассылок, напоминаний, мастера выплат и пикеров.
- 2026-12-01 — `POST /api/admin/team/{uid}/schedule-exempt` («Не требовать график», миграция 55, `schedule_exempt`
  в карточках); `user_ids` в `POST /api/admin/assign/notice` — тестовая рассылка выбранным людям.
- 2026-12-08 — формат «Имя Ф.» на экранах сотрудника (админка осталась на «Фамилия Имя О.»): `public_user` несёт
  **оба** поля — `name` (полное) и `short_name` («Имя Ф.», `svc.short_name`); `GET /api/ladder/leaderboard`,
  коллеги в `GET /api/schedule/week` и `GET /api/me/referrals` отдают короткое имя в `name`; в рейтинге событий
  (`events.view.leaderboard`) и участниках целей — поле `short_name` рядом с полным `name`; карточка профиля
  без username (`POST /api/profile-link`) показывает «Имя Ф.». Хелперы `svc.short_name`/`svc.short_fio`
  (ростер распределения `assign._roster` переведён на `svc.short_name`).
