# Справочник REST API

**Обновлено:** 2026-12-25 · **Исходники:** `backend/app/api.py` (все маршруты), фронтенд-клиент `frontend/src/lib/api.ts`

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
| `GET /api/me` | всё о текущем: user, role_title, capabilities, products, manageable_products, training, manuals, internship, pricing, global_link, header, events, `festive_theme` (новогодняя тема), `snow_enabled` (19.12 — снег отдельным ключом, не зависит от темы), `header_image_url` (10.12); 24.11: `pricing.point_locked` — настройка «Запретить самостоятельно выбирать точку» действует на этого человека; `experience_directions` — список направлений опыта для анкеты (у незарегистрированного и у кандидата); у кандидата в `application` — `form` (значения анкеты для «Обновить анкету»), `id`, `editable` (анкета в `new`/`scheduled`), `updated_at`, `updated` (переписывалась ли анкета), `reject_side` (`staff`/`candidate`/null — кто отказал), `training` — дата, время, место и `training_confirmed_at` записи (подтверждена — кнопкой или ответом «Я могу» на приглашение), `refresh` — просьба актуализировать анкету или null: `{state: pending|overdue|done|declined, sent_at, sent_text, hours, wait, reminded, reminded_at, overdue_at, overdue_text, overdue_hours, overdue_wait, refreshed_at, refreshed_text}` (времена ISO, `*_text` — как на экране, `wait` — сколько прошло) |
| `POST /api/register` | анкета кандидата; блок опыта: `exp_kind` (`none`/`no_people`/`people`/`both`), `exp_sphere`, `exp_people` (список названий из `experience_directions`), `exp_duration` — 422 `exp_required`/`bad_exp`/`exp_sphere_required`/`exp_people_required`/`exp_people_unknown`; форма совсем без `exp_kind` (приложение открыто до обновления) принимается с пустым блоком |
| `POST /api/me/application` | «Обновить анкету»: поля анкеты (те же, что в `/api/register`, без `priority`) + `truthful`, `consent`, `application_id` (необязателен: сверяется, чтобы не перезаписать не ту анкету); пишет в ту же анкету, блок опыта обязателен; статус, приоритет и обучающий не меняются; → `{application: {status, updated_at, form}}`; 404 `not_found`, 409 `bad_status` (стажировка/завершена), 422 `consent_required`; журнал `APPLICATION_UPDATED`; ответ на просьбу актуализировать: у ждущей актуализации анкеты (`refresh_state='pending'`) сохранение ставит `refresh_state='done'` и `refreshed_at` |
| `GET /api/me/referrals` · `/qr` | реферальная ссылка (TTL, секунды), QR SVG, список приглашённых; 19.11: у каждого `hidden` и `bonuses [{stage, amount, paid, status}]` — бонус «ждёт выплаты» (`active`) / «выплачен» (`offset`), статус меняет только выплата; `declined` — приглашённый отказался от онбординга сам (без причины и дат) |
| `POST /api/me/referrals/{app}/hide` | 19.11: `{on}` — пригласивший скрывает своего реферала из списка (чужой — 403 `forbidden`) |
| `PATCH /api/me/work-status` | «Работаю/Не работаю» (18.11: сам сотрудник не переключает — 403; персонал свой статус меняет) |
| `PATCH /api/me/notifications` | включить/выключить напоминания |
| `POST /api/profile-link` | карточка человека без username (в чат с ботом) |
| `GET /api/points` | справочник точек; 24.11: каждая несёт `bonus {tiers: [{from, amount}], days: [0..6]}` (пустые `tiers` — надбавки нет); 11.12: `capacity_days {"6": 1}` — лимиты людей по дням недели |

## Профиль, реквизиты, история, смены

`GET/PUT /api/me/payment-profile` · `GET/POST /api/me/profile` (заявка) · `GET /api/me/penalties` (штрафы/бонусы) ·
`GET /api/me/finances` · `GET /api/me/payouts` и `GET /api/me/payouts/{id}` (25.12 ТЗ №13: история выплат сотрудника
с разбивкой без рублей штрафов, % качества за период, суммы «заработано/выплачено/к выплате»; карточка — расчёт
со ставками и формулой; чужая выплата — 404, voided-строки не показываются) · `GET /api/schedule/week?offset=` · `GET /api/history` ·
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
Запросы исключения: `POST /api/limit-requests` `{date, volume, comment?, point?, idempotency_key}` (409 `already_pending`,
409 `limits_off`; 25.12 «Пешеходы» №12: при включённой настройке `limit_request_point` точка обязательна — без неё
422 `point_required`, с ней — сохраняется в `limit_requests.point` и идёт в уведомление и «Лимиты»),
`POST /api/limit-requests/{id}/cancel` (своя, только pending), `GET /api/limit-requests/mine`.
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
25.12 «Пешеходы» №16: `GET /api/me/contacts` несёт `replacement` — активную заявку «Запросить замену номера» (плашка
«Руководитель просит заменить номер»); открытие экрана (из уведомления или плашки) переводит заявку «Отправлен» →
«Ждёт номер» (`contact_requests.seen_at`, журнал `CONTACT_REPLACEMENT_SEEN`).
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

**Запрос замены номера (25.12 «Пешеходы» №16).** Таблица `contact_requests` (миграция 96, статусы `sent` «Отправлен» →
`waiting` «Ждёт номер» → `done` «Выполнен» / `cancelled` «Отменён»); разрешена и когда номер есть, и когда его нет,
сама не истекает; право `contacts` по сфере человека (как подтверждение заявок). Маршруты: `POST /api/admin/team/{uid}/contact-request`
`{reason?, idempotency_key}` — активная заявка одна (409 `already_requested`), сотрудник получает уведомление с кнопкой
на контакты; `GET /api/admin/team/{uid}/contact-requests` — история (кто, когда, причина, исход); `POST /api/admin/contact-requests/{id}/cancel`
`{idempotency_key}` — отменить. Заявка закрывается сама («Выполнен»), когда контакты подтверждены — заявка сотрудника
одобрена или руководитель вписал номера сам (единый источник номера — по-прежнему `user_contacts`); идёт с аккаунтом
при удалении.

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
`POST /api/admin/team/{uid}/schedule-exempt` `{on, idempotency_key}` (01.12, право `work_status`, сфера `manages`): «Не требовать график» (в карточке с 25.12 — выключенное «Отмечает график») — `users.schedule_exempt` (миграция 55), событие `SCHEDULE_EXEMPT_SET`; не себе (409 `self`), цель approved (409 `not_approved`); при включении прощаются висящие нарушения `unmarked`; ответ `{user, cleared}`; человек исчезает из «Дня»/счётчиков/напоминаний, автопроверки и ручной штраф за день его не касаются (409 `exempt`) ·
`POST /api/admin/team/{uid}/assign-exempt` `{on, idempotency_key}` (09.12, право `work_status`, сфера `manages`, себе — можно): «Не показывать в распределении» (в карточке с 25.12 — выключенное «Участвует в распределении») — `users.assign_exempt` (миграция 63), событие `ASSIGN_EXEMPT_SET`; цель approved (409 `not_approved`); ответ `{user}`; человек исчезает из «Смены → Распределение» у всех, включая себя (`assign.may_assign` — false, назначение 403 `forbidden`); смены и «День» не затрагиваются ·
`POST /api/admin/team/{uid}/rating-exempt` `{on, idempotency_key}` (09.12, право `work_status`, сфера `manages`, себе — можно): «Не учитывать в рейтинге» — `users.rating_exempt` (миграция 64), событие `RATING_EXEMPT_SET`; цель approved (409 `not_approved`); ответ `{user}`; человек вне рейтинга LADDER (`ladder._ranked`) и снапшотов мест, статус и LP целы; скрытые из команды исключены из рейтинга и `ladder.overview` автоматически ·
`POST /api/admin/team/{uid}/limits-history` `{on, idempotency_key}` (11.12, право `work_status`, сфера `manages`, себе — можно): «Показывать объём прошлых дней» — `users.limits_history` (миграция 78), событие `LIMITS_HISTORY_SET`; цель approved (409 `not_approved`); ответ `{user}`; в «Графике» у человека прошедшие дни показывают факт против лимита («Сделано 430 из 400»), `week_limits.show_history` открывает ему полную индикацию (`limit`/`done`/`reserved`/`available`, 19.12) даже при выключенной общей видимости; только отображение — резерв, блокировка записи и исключения не меняются ·
`POST /api/admin/team/{uid}/refresh-username` `{idempotency_key}` (25.12 «Пешеходы» №6, право `profiles`): Telegram переспрашивается в маршруте (`get_chat`), сервис пишет через `touch_username` и журналирует `USERNAME_REFRESHED` (старое → новое); чата с ботом нет — 409 `no_chat` («бот ещё не писал этому сотруднику — откройте профиль по ID»), username так и не появился — 200 и `username: null`; идемпотентность по ключу ·
`POST /api/admin/team/{uid}/remind-username` `{idempotency_key}` (25.12 «Пешеходы» №6, право `profiles`): напоминание сотруднику, как задать username («Настройки → Имя пользователя») и зачем; журнал `USERNAME_REMINDER_SENT` ·
`POST /api/admin/team/{uid}/delete` `{idempotency_key}` (право `delete_accounts` — только владелец, грантом не выдаётся): полное удаление аккаунта со всеми данными (смены, отчёты, деньги, анкеты и обучение, «Карьера» и LP, лимиты, качество, опросы, заявки на инструкторство, ссылки, гранты, журнал человека; устройство — [[03 - Роли и права]], «Полное удаление аккаунта»), чужие записи остаются — ссылки на человека обнуляются; не-владельцу нельзя (403 `forbidden`, и с выданным раньше грантом), владельца — нельзя (409 `owner`), себя — нельзя (409 `self`); неизвестная карте ссылка на человека — 409 `linked`, ничего не изменилось; перед удалением — исключение из групп Telegram; в журнале `ACCOUNT_DELETED` под актором (внутренний номер, статус и счётчики убранных строк — без ФИО и Telegram ID); ответ `{deleted, changed}`; после удаления живая ссылка регистрирует человека с нуля ·
`POST /api/admin/team/{uid}/grants` — личные разрешения (30.11): тело `{grants: {capability: bool}, idempotency_key}` —
частичная карта, выдаётся любая capability, входящая в `GRANTABLE` ([[03 - Роли и права]]; `roles`/`grants`, управляющие права LADDER, `finance` и `delete_accounts` — 422 `bad_capability`), цель — approved, не владелец
(409 `owner`), не себе (409 `self`), не заблокированный (409 `blocked`); ответ `{user, grants: [capability…], changed}`,
в `GET /api/me` и «Команде» `grants` — список capability · `GET /api/admin/grants-catalog` (право `grants`) — каталог
выдаваемых прав: `{groups, items: [{capability, title, hint, group, danger, implies}]}` ·
инвайты `GET/POST /api/admin/invites`, `/{id}/revoke|qr`, `POST /api/admin/invites/rotate` · попытки доступа
`GET /api/admin/access-attempts`, `POST /api/admin/access-attempts/restore` · группы `GET/POST /api/admin/groups(/check|/invite|/mode|/not-newbie|/remove)`.

## Админ: смены, день, отчёты, дисциплина, факт дня

`GET /api/admin/raspred(/today|/tomorrow)` · `GET /api/admin/day` · `POST /api/admin/day/{day}/mark|remind|fine` ·
**19.12 (ТЗ индикации объёма дня):** в ответах `GET /api/admin/day`, `/api/admin/raspred*`, `/api/admin/assign` — поле
`volume_summary` (`limits.summary_for_ids`): `{requested, done, pending_fact, people, limit, available, over, pct_done, pct_fill}`;
у тренера/инструктора requested/done/pct_done — его сферы, limit командный, плюс `team_requested`/`team_done`;
в неделе (`week.limits`) у дней добавлены `pct_done`/`pct_fill`/`pending_fact`/`people`, у недели — `week.pct_done`;
руководитель видит цифры и при выключенной системе лимитов (`enabled: false`, дни с цифрами без лимита) ·
`GET /api/admin/reports(/counts)` · `GET /api/admin/stats` · `GET /api/admin/penalties` · `PATCH /api/admin/shifts/{id}` ·
аналитика (09.12, право `analytics`) `GET /api/admin/analytics/people?show_blocked=` · `GET /api/admin/analytics/person?user_id=&from=&to=` · `POST /api/admin/analytics/quality` · `GET /api/admin/analytics/series` · `GET /api/admin/analytics/team` · `GET /api/admin/analytics/efficiency` (25.12) · `GET /api/admin/analytics/bounds` · `POST /api/admin/analytics/export` · `GET /api/admin/analytics/trends` ·
`POST /api/admin/shifts/{id}/review|review-fine|no-show|result|delete` · `GET /api/admin/violations` · `POST /api/admin/violations/scan` ·
`POST /api/admin/violations/{id}/fine|waive` · `GET /api/media/violation/{id}/{index}` ·
факт дня `GET /api/admin/day-actuals?days=N` (1–400, по умолчанию 14 — история за всё время, 10.12; с 18.12 ещё `since` — граница «не требовать факт раньше даты»), `POST /api/admin/day-actuals/since` (18.12, аудит: `{since?, idempotency_key}`, пусто — сегодня, будущее — 422 `bad_date`; маршрут стоит раньше `{day}`), `POST /api/admin/day-actuals/{day}`, `POST …/{day}/annul` · `GET /api/media/tx/{id}`.
**«Замеры» (25.12, ТЗ «Пешеходы» №10 — [[31 - Замеры работы]], право `work_checks`)**:
`POST /api/admin/work-checks?user_id=&shift_id=&measured_at=&confirm=` — фото сырым телом (jpg/png/webp ≤ 10 МБ,
как у отчётов) → черновик-карточка `{check, ocr_budget?}`: OCR «имя → сколько сделано» (общий лимит
распознаваний), смена по дню и времени замера, часы/ед-час/прирост против последнего подтверждённого замера
смены; сомнительное распознавание — `check.reasons` (ничего не записано, ждёт подтверждения), повтор того же
файла по этой смене — 409 `duplicate`; `GET /api/admin/work-checks?day=&user_id=` → `{day, items, people[],
team}` (итог/прирост/ед-час/% запроса по людям + командный результат day_actuals, черновики рядом);
`GET /api/admin/work-checks/{user_id}/history` → `{items}` (confirmed + corrected, новыми сверху);
`POST /api/admin/work-checks/{id}/confirm` `{user_id?, units?, kind?, note?, idempotency_key}` → `{check, changed}`
— запись замера (без сотрудника — 422 `user_required`, повторный confirm — 409 `already_confirmed`);
`POST /api/admin/work-checks/{id}/correct` `{units, kind?, note?, idempotency_key}` — правка новой строкой
(`supersedes_id`, старая → `corrected`); `POST /api/admin/work-checks/{id}/discard` `{idempotency_key}` —
удалить черновик; `GET /api/media/workcheck/{id}` — фото замера (подписанная ссылка). В ответе события
`GET /api/admin/events` — `work_checks` (замеры, привязанные к событию).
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
нет подтверждённых отчётов). `GET /api/admin/analytics/efficiency?from=&to=` (25.12, ТЗ «Пешеходы» №2, право
`analytics`, сфера как в `team`) → `{from, to, prev_from, prev_to, settings, team, people[], points[], trainers[],
instructors[], candidates[]}` — слой «Эффективность»: личная цель = запрос × min(1, выдано ÷ план команды) за день,
зоны «ниже нормы/в норме/выше нормы», балльная оценка 0–100 (веса `eff_*`, сумма 100), динамика ▲/▼/—, флаги,
рекомендации, среднее по PRIME; только расчёт и рекомендации, статусы LADDER не меняет (§23 п.16).
`GET /api/admin/analytics/bounds` → `{first_shift, first_fine, first_quality, first_date}` —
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
в списке, по умолчанию `false`; строка несёт `blocked: bool`; 25.12 №1: ответ несёт `lazy_rule {enabled, allowance_pct,
multiplier}` — параметры правила v3 для формулы у копилки), `POST /api/admin/payouts` (choices с `amount`; отмеченный
заблокированный принимается — сервер включает заблокированных в расчёт фиксации, в выплату идут только отмеченные;
08.12: `notify`/`notify_all` (оба по умолчанию `true`) — после успешной фиксации создаётся рассылка-уведомление
с подписью «от администратора» и периодом выплаты (25.12, ТЗ «Пешеходы» №15: текст — редактируемый шаблон
`payout_commit_notice` с {period}/{total}/{people}/{banks}; отправка выключается настройкой `payout_commit_notice_enabled`),
`payout_batches.notify_broadcast_id`; повтор с тем же ключом уведомление не дублирует; 25.12: `expected` — итоги
последнего подтверждённого предпросмотра, сервер сверяет со свежим пересчётом, расхождение — 409 `calc_changed`
с пересчитанными строками (`rows`, `total`), ничего не фиксируется; фиксация помечает черновик мастера
`committed_batch_id`),
`GET /api/admin/payouts(/{id})` (в списке — флаг `ocr` и `ocr_budget`: счётчик распознаваний — `limit`, `left` (null — не
считается), `reserve`, `paused`, `refused`, `until` (ISO), `until_hm`; null, когда распознавание не настроено),
`POST /api/admin/payouts/{id}/edit|annul|excel` ·
25.12 (ТЗ «Пешеходы» №15, право `money`): черновик мастера `GET|PUT|DELETE /api/admin/payouts/draft`
(PUT `{revision, state}`; 0 — создать; устаревшая ревизия — 409 `stale_revision` с текущим черновиком в `draft`,
зафиксированный — 409 `committed`) · фото черновика `POST /api/admin/payouts/draft/photo` (raw-картинка →
`{id, url, sha256}`, дедуп по sha256; просмотр — подписанная `GET /api/media/draft/{id}`, право `admin_user`) ·
«Переводы» `GET /api/admin/payouts/{id}/transfers` (строки: сумма/выплачено/остаток/статус `unpaid|partial|paid` и
история отметок; группы по банкам с `closed` — «Банк закрыт»; общий `progress`) · отметки `POST /api/admin/payouts/{id}/mark`
(`{item_id, amount?, comment?, idempotency_key}`; без `amount` — весь остаток; сумма отметок строки не больше строки —
422 `overpay`; аннулированная выплата — 409 `annulled`) · `POST /api/admin/payouts/{id}/unmark`
(`{item_id, mark_id?, comment?}` — снять всегда, история остаётся) ·
`POST /api/admin/lazy-pool/reset` (18.11: обнулить копилки налога на лень) ·
`GET /api/admin/lazy-history?user_id=` (10.12: дни отбираются по правилу своего дня — v2 «ниже порога ИЛИ запроса»,
в строках `tolerance` — допуск выдачи команды этого дня, у старых дней 0; копилка — `payouts.lazy_pool` с границей
`raw:lazy_rule_v2_since`, допуск `lazy_day_tolerance` меняется `PATCH /api/admin/settings`, право `money`;
25.12 №1: у дней правила v3 — `rule/goal/shortfall/shortfall_pct/allowance/multiplier/units`, рядом параметры
`rule_v3 {enabled, since, allowance_pct, multiplier}`) ·
`POST /api/admin/lazy-pool/convert/preview` и `POST /api/admin/lazy-pool/convert` (25.12 ТЗ №7: предпросмотр и
проведение конвертации копилки налога на лень в штрафные единицы — `пол(units × (rate_base − rate_lazy) ÷ unit_rate)`,
дробный остаток остаётся в копилке; право `money` — только владелец; идемпотентность по ключу; при конвертации
штраф `source='lazy_conversion'` и строка `lazy_writes`) ·
`GET /api/admin/lazy-conversions?user_id=` (25.12: история конвертаций человека) ·
`POST /api/admin/payouts/parse-photo?network_id=&confirm=1&fresh=1` (raw-картинка ведомости → `{rows, dropped, cached,
ocr_budget}`; строки с сопоставлением команде, в БД пишется только счётчик лимита. `confirm=1` — приложение спросило,
прежде чем потратить одно из последних распознаваний; `fresh=1` — спросить модель заново, хотя это фото уже
распознано (иначе прежний результат, `cached: true`). Ошибки: 409 `ocr_not_configured`; 409 `ocr_confirm` — остались
последние распознавания, нужно спросить владельца (`detail` — текст вопроса); 409 `ocr_busy` — фото этого человека уже
распознаётся; 429 `ocr_limit` — перерыв или замок OpenCode; 415 `bad_image`; 502 `ocr_error`; 502 `ocr_unreachable`;
504 `ocr_timeout`. Ответы об ошибке несут `ocr_budget`, если он изменился; вообще в JSON ошибки попадают и
дополнительные поля `ServiceError.data`) ·
продуктовые выплаты `POST /api/admin/alice/payout/preview|commit`.

## Админ: финансы владельца (11.12 — [[28 - Финансы владельца]])

Префикс `/api/admin/finance`, право `finance` — **только владелец** (грантом не выдаётся; грант `finance`
игнорируется даже при прямой записи в `user_grants`). **Чтение всегда возвращает настоящие данные**, в каждом
списке поле `enabled`; изменяющие при выключенной системе — 409 `finance_disabled` + `idempotency_key` (кроме настроек).
**Контракт списков**: `limit` (по умолчанию 50, максимум 200 — большее обрезается), `offset`
(по умолчанию 0), ответ `{"items": [...], "total": N, "enabled": true|false}`, `total` — по всем строкам фильтра;
суммы (`sums`) — по всем строкам фильтра, не по странице; у задач `status=open` — открытые (pending+partial).
**Ключ идемпотентности, занятый другим действием** (фонда или чужого модуля), — 409 `idempotency_key_reused`.

- `GET /api/admin/finance` — сводка (enabled, modules, split, balances, expected, reserve_target/progress,
  big_expense, month, last_reconciliation, recent_ops, open_tasks).
- `GET/PATCH …/settings` — 11 ключей `finance_*` + модули/режимы `finance_mod_*`, `finance_lazy_mode`, `finance_referral_mode` (PATCH работает и при выключенной системе; модуль не включить
  при выключенной системе — 422 `finance_module_requires_system`). Общий `PATCH /api/admin/settings` ключи
  `finance_*` не принимает (422 `finance_settings_elsewhere`), не-владельцу в GET они не показываются.
- `POST …/tasks/{id}/check` — закрытие задачи в статусе `needs_check` («Проверено: внесённое остаётся в фонде»).
- `GET …/analytics?from=&to=` — аналитика фонда за период (до 10 лет) с сравнением с прошлым периодом; `POST …/export` (`kind=report`) выгружает книгу с 6 листами в Telegram ([[28 - Финансы владельца]]).
- **Сборы** (`/api/admin/finance/collections` — владелец; `/api/collections` — сотрудник): список/создание/карточка/правка (с версионированием условий), `status`, `close`, `annul`, `invite`, `approve`, `decline`, `remove` (с флагом возврата), `media` (до 10 фото); сотрудник — `GET /api/collections`, `GET /api/collections/{id}`, `POST …/join|leave|decline` ([[30 - Сборы и подписки]]).
- **Подписки** (`/api/admin/finance/subscriptions` — владелец; `/api/subscriptions` — сотрудник; `/api/admin/subscription-delivery` — право `subscription_delivery`, без цен и процентов): список/создание/карточка/правка условий, подключение, периоды, подтверждение ручной оплаты, продление, отказ/отключение с расчётом возврата, выдача услуги (`delivered`); сотрудник — `GET /api/subscriptions`, `GET /api/subscriptions/{id}`, `POST …/join|pay|cancel|toggle-renew` ([[30 - Сборы и подписки]]).
- **Магазин** (25.12, №11; `/api/shop*` — сотрудник, `/api/admin/shop/accrual*` — право `money`): `GET /api/shop` (каталог позиций `shop=1` с ценой для этого сотрудника + баланс), `GET /api/shop/my` (баланс, начисления, покупки со снимками), `GET /api/shop/{id}`, `POST /api/shop/{id}/buy` (нехватка — 409 `insufficient_units`); начисление: `GET /api/admin/shop/accrual/preview?date_from=&date_to=` (принятые к оплате единицы периода), `POST /api/admin/shop/accrual` (422 `over_proposed`), `POST /api/admin/shop/accruals/{id}/correct` (корректировка, ниже нуля — 422 `negative_balance`), `GET /api/admin/shop/accruals` ([[30 - Сборы и подписки]]).
- `GET/POST …/sources`, `PATCH/DELETE …/sources/{id}` — источники (custom создаёт владелец; встроенному — только
  его поле; архив custom без ссылок, иначе 409 `in_use`).
- `GET/POST …/split` — распределение (сумма 100, иначе 422 `bad_split`; новая версия — только будущие взносы).
- `GET …/tasks?status=&limit=&offset=`, `POST …/tasks`, `GET …/tasks/{id}`, `POST …/tasks/{id}/pay|annul`, `POST …/tasks/merge` —
  задачи пополнения («Деньги внесены»: 422 `too_much` сверх остатка открытой, `task_closed` у закрытой; объединение
  2+ без взносов, иначе 422 `has_payments`). Статус задачи пересчитывается единой функцией при любом изменении
  суммы/взносов; `left` закрытых задач — 0.
- `GET …/accruals?status=&kind=&task_id=&limit=&offset=`, `POST …/accruals` (place queue/task), `POST …/accruals/{id}/void|adjust`
  (adjust не меньше внесённого — 422 `below_paid`; задача может закрыться — история и аудит).
- `GET …/ops?kind=&category=&source_id=&task_id=&expense_id=&from=&to=&limit=&offset=` — журнал (sums по всем строкам);
  `POST …/ops/{id}/correct` — корректировка (422 `comment_required`/`bad_delta`).
- `GET …/expenses?status=&category=&subcategory_id=&q=&hidden=&from=&to=&limit=&offset=`, `POST …/expenses`, `GET/PATCH …/expenses/{id}`,
  `POST …/expenses/{id}/post|annul|restore|refund|hide`, `POST …/expenses/{id}/media` (сырое фото; проверки до приёма,
  только draft/planned), `DELETE …/expenses/{id}/media/{index}` (только draft/planned).
- `GET/POST …/subcategories`, `PATCH/DELETE …/subcategories/{id}` — подкатегории (удаление — в архив).
- `GET/POST …/reconciliations` — сверка (баланс не меняет); `GET …/audit?action=&entity=&entity_id=&limit=&offset=` — аудит.
- `POST …/export` — Excel владельцу в Telegram (kind ops/expenses/tasks/audit, from/to) → `{"ok": true}`;
  каждая выгрузка пишет строку аудита `export` с видом и периодом.
- Денежные поля тел — строгие целые (`StrictInt`): `true`, `"5"`, `1.0`, `1e3` → 422 до логики.
- `GET /api/media/fund-expense/{id}/{index}?exp=&sig=` — фото чека: подписанная ссылка + только владелец.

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
— «События и цели — вся команда». События журнала: `DUEL_CREATED`, `DUEL_ACCEPTED`, `DUEL_DECLINED`,
`DUEL_CANCELLED`, `DUEL_ENTRY`, `DUEL_ENTRY_CONFIRMED`, `DUEL_ENTRY_REJECTED`, `DUEL_FINISHED`, `DUEL_STAKE`, `DUEL_TRANSFER`.

## Админ: онбординг и обучение

`GET /api/admin/onboarding` (18.11: у тренеров в `trainers` — `role` для приоритета в списке; 19.11: в анкетах
`priority` и `waiting {hours, text}` — «сколько ждёт» в «Ожидают рассмотрения»; в `done` заблокированные
не показываются и не считаются, скрытые (`hidden` в анкете) — только в блоке «Скрытые» на клиенте;
в каждой анкете `exp_kind`, `exp_sphere`, `exp_people` (список), `exp_duration`, `experience` — опыт работы
словами, `updated_at`; `rating` — рейтинг кандидата {score 0–100, hours — сколько часов ждёт в онбординге, parts:
[{key, title, points}]} ([[10 - Обучение кандидата]], «Рейтинг кандидата»); `refresh` — актуализация анкеты (тот же
блок, что в `GET /api/me`, у «Обучения» тоже) и `reject_side`; в `counts` — `refresh`, число анкет с просроченной
актуализацией — ярлык вкладки; `sales` — в списке направлений есть «Продажи», предлагать фильтр «опыт в продажах») ·
`GET /api/admin/onboarding/refresh` — вкладка «Актуализация»: `{pool, items, counts}` — кому ещё можно отправить
просьбу (`pool`), кого просили (`items`, новые сверху), счётчики `{pool, pending, overdue, done, declined, undelivered}`
(`overdue` — только чей срок просрочки наступил) ·
`POST /api/admin/onboarding/refresh` — `{ids: [id…] | null, idempotency_key}` (`null` — все из пула; до 300): помечает
анкеты ждущими ответа и отправляет им сообщение с кнопками → `{sent, counts}`; право `registrations`; 409 `not_asked`
(часть выбранных уже не ждёт актуализации), 409 `nobody` (некому); повтор с тем же ключом — ничего нового ·
`POST /api/admin/onboarding/refresh/resend` — `{idempotency_key}`: «Повторить недоставленным» → `{sent, counts}`; 409 `nobody` ·
`POST /api/admin/onboarding/refresh/remind-overdue` — `{idempotency_key}` (25.12, хотфикс): «Напомнить просрочившим» —
ручное напоминание всем просрочившим (до 500 за раз): счётчик +1 и новый срок каждому → `{sent, counts}`; 409 `nobody` ·
`POST /api/admin/onboarding/{id}/refresh-remind` — `{idempotency_key}`: «Напомнить ещё» по одной ждущей ответа анкете →
`{application}`; 409 `bad_status` ·
`GET /api/training-day?day=ГГГГ-ММ-ДД` — «Обучающие на дату» (без даты — сегодня): `{date, trainers: [{id, name, username,
telegram_id, role, ready, recommended, current}], assigned: [{id, full_name, time, location, trainer_id, trainer_name,
confirmed}], current, recommended}` — кого можно отметить готовым (владельцы, тренеры, все с доступом к «Обучение» и те,
у кого уже есть кандидат на дату; сверху владельцы, потом тренера), у каждого — записанные на дату и рекомендуемое
число; читает тот, у кого право `registrations` или доступ к «Обучение» (иначе 403 `forbidden`) ·
`PUT /api/admin/training-day` — `{date, trainers: [{id, recommended}], idempotency_key}` (до 200 человек; `recommended` —
целое 1–20, по умолчанию 1): названные заменяют список даты → тот же ответ; право `registrations`; 422 `past_date`
(дата прошла), `bad_recommended`, `bad_trainer` (не владелец, не тренер, без «Обучения» и без кандидата на дату); повтор
с тем же ключом — ничего нового; событие `TRAINING_DAY_SET` ([[10 - Обучение кандидата]]) ·
`GET /api/admin/training-waves` — приглашения на дату, волны — последние сверху: `{items: [{id, date, date_text, weekday,
time, location, status, created_at, sent_text, hours, wait, author, counts, trainers}]}` (`counts`: total, delivered, sending,
undelivered, can, cannot, waiting, overdue, selected, not_selected, left); право `registrations` ·
`GET /api/admin/training-waves/new?date=ГГГГ-ММ-ДД` — материал новой волны: `{date, date_text, weekday, time, location}`
(время и место последней волны), `candidates` — карточки анкет с полями `training_on` (обучение уже назначено на другую
дату) и `invited` (приглашён на эту дату волной в работе) — ⭐ выше рейтинга, при равном новее, в каждой карточке
`rating`; `trainers` — список даты, `points`, `sales` (предлагать ли фильтр «опыт в продажах»); 422 `past_date` ·
`GET /api/admin/training-waves/preview?date=&time=&location=` — `{text}`: сообщение как его прочитает кандидат ·
`GET /api/admin/training-waves/{id}` — волна целиком: то же и `trainers` с нагрузкой на дату, списки приглашений `can`
(⭐ выше рейтинга, при равном — кто раньше ответил; у каждого `rating`), `cannot`, `waiting`, `rest` (выбранные и не выбранные), `options`: `[{id, name, recommended, current}]` — обучающие выбора с местами на дату, `seats` — рекомендуемых мест всего; приглашение: `{id, wave_id,
application_id, date, time, location, state
(invited/overdue/can/cannot/selected/not_selected), status, delivered (null — не отправлено), sending, undelivered, active,
application_status, stage_title, invited_at, invited_text, hours, wait, answer, answer_title, answered_at, answered_text,
answer_minutes, first_answered_at, answer_prev, answer_prev_title, answer_changes, late_answer, late_answer_title,
late_answered_at, late_answered_text, reminded, reminded_at, reminded_text, overdue_at, overdue_text, overdue_hours,
overdue_wait, selected_at, selected_text, trainer, full_name, username, telegram_id, priority, experience, rating, ended}`
(`rating` — {score 0–100, hours, parts: [{key, title, points}]}; null — анкеты нет; [[10 - Обучение кандидата]], «Рейтинг
кандидата»); `ended` — {kind: cancel/no_show, at, text, reason} или null: чем закончилось обучение выбранного — отмена или неявка); 404 `not_found` ·
`POST /api/admin/training-waves` — `{date, time?, location?, candidates: [id анкет] (1–300), trainers: [{id, recommended}],
idempotency_key}`: волна, обучающие и приглашения пишутся сразу, сообщения уходят в фоне → `{wave, queued}`; 422 `past_date`,
`bad_time`, `bad_recommended`, `bad_trainer`, `nobody` (пустой список кандидатов), 409 `not_available` (кто-то из выбранных
больше не подходит на дату — обновить экран); повтор с тем же ключом — `{wave, queued: 0}` ·
`POST /api/admin/training-waves/{id}/resend` — `{idempotency_key}`: повтор недоставленным → `{queued, wave}`; 409 `sending`
(отправка ещё идёт), `nobody`, `bad_status`; 404 `not_found` ([[10 - Обучение кандидата]]) ·
`POST /api/admin/training-waves/{id}/select` — `{time, location, chosen: [{application_id, trainer_id}] (1–300), force?, idempotency_key}`: окончательный выбор — каждому выбранному обычное назначение обучения, «Я могу» — подтверждение при тех же времени и месте, остальные согласившиеся — `not_selected` и сообщение; всё пишется одной транзакцией, сообщения уходят в фоне → `{wave, queued}`; 422 `bad_time`, `required`, `nobody`, `bad_choice`, `past_date`; 409 `bad_status` (волна уже с выбором или закрыта), `not_available` (кто-то из выбранных больше не подходит), `trainer_overloaded` (сверх рекомендуемых мест — без `force`, ничего не записано); повтор с тем же ключом — `{wave, queued: 0}` ·
`POST /api/admin/training-waves/{id}/close` — `{idempotency_key}`: закрыть без выбора — никого не назначает, согласившиеся `not_selected` с сообщением → `{wave, queued}`; 409 `bad_status`; 404 `not_found` ([[10 - Обучение кандидата]]) ·
в `GET /api/admin/onboarding` — счётчик `counts.waves` (ответившие «Я могу» в открытых волнах) и в каждой карточке —
`invitations`: `[{wave_id, date, time, location, status, answer_title, overdue, changes, late_answer, wave_status}]`;
порядок «по времени ответа» на карточке волны экран считает сам из `answered_at` ·
**18.12 (ТЗ онбординга §12, §15) — переход в штат и история.** `POST /api/admin/onboarding/{app}/start-training` и
`POST /api/admin/onboarding/{app}/stage` (этап 1) принимают необязательные `network_id` и `instructor_id` — тем же
действием человек ставится в сеть и под инструктора этой сети (`networks.place`), только у кого есть право «Сети»
(иначе 403 `owner_only`, ничего не записано); 409 `other_network` (инструктор из другой сети), `not_employee`;
422 `network_required` (инструктор без сети); 404 `not_found` (архивная сеть, не инструктор). В карточке ответа —
`network_id`, `network`, `instructor`, `manager`, `manager_tg` (`{telegram_id, username}` — «Руководитель» на карточке
открывает профиль в Telegram, как «Пригласил(а)» и «Тренер», 18.12 аудит). В `GET /api/admin/onboarding` — `networks: [{id, name, trainer:
{id, name} | null, instructors: [{id, name}]}]` (активные сети, только держателю права «Сети», иначе `[]`) и те же
поля в каждой карточке. `GET /api/admin/onboarding/{app}/history` — история кандидата, свежие сверху:
`{items: [{at, kind, title, text, by}]}` (право `registrations`; 404 `not_found`) ([[10 - Обучение кандидата]]) ·
`GET /api/admin/onboarding/{app}/trainer-preview` ·
`POST /api/admin/onboarding/{app}/trainer|trainer-message|timer-reset|priority|hide|remind-referrer|training|reject|cancel-training|start-training|cancel-ack|return|contact|internship|stage|internship-units` — 18.12 (ТЗ онбординга §16): права по маршрутам: чтение доски, истории, актуализации, `GET /api/training-day` и `GET /api/admin/training-waves*` — `candidates_view` (открывается любым правом онбординга); `trainer*`, `timer-reset`, `priority`, `remind-referrer`, `training`, `cancel-training`, `cancel-ack`, `return`, `contact`, `PUT /api/admin/training-day` — `training_assign`; `POST /api/admin/training-waves`, `resend`, `select`, `close` — `training_waves`; `start-training`, `internship`, `stage`, `internship-units`, `training-requests/{id}/decide` — `training_confirm`; `refresh` (POST), `reject`, `return`, `hide`, `training-access`, `team/{id}/access` — `registrations`
(`internship-units`, 18.11: `{units}` — правка зачёта стажировки владельцем; цель закрывает стажировку;
`priority`, 19.11: `{on}` — приоритетное обучение на любой анкете;
`hide`, 19.11: `{on}` — «Скрыть»/«Вернуть» завершённой анкеты, только `done`, иначе 409 `bad_status`) ·
`POST /api/admin/training-requests/{id}/decide` · тренер: `GET /api/training`, `POST /api/training/{app}/request|confirm|schedule|cancel|finish`.
**18.12 (ТЗ онбординга §4) — нагрузка обучающего.** `POST /api/admin/onboarding/{app}/training`, `POST /api/training/{app}/schedule`
и `POST /api/admin/training-requests/{id}/decide` принимают необязательный `force`. Если у обучающего на дате уже
`recommended` кандидатов со статусом `scheduled` (переносимый не в счёт), без `force` — 409 `trainer_overloaded` («На ДД.ММ
у Фамилия Имя уже N кандидат(а/ов), рекомендуется M: превысить можно кнопкой «Всё равно назначить»»), с `force` —
назначение проходит; при отказе `decide` запрос снова ждёт решения ([[10 - Обучение кандидата]]).
**10.12:** `start-training` открывает доступ к приложению И сразу начинает стажировку (`training.start` →
`recruiting._internship_begin`, одна транзакция; кандидату уходит приветствие стажировки); одобрение запроса `start`
делает то же. `internship` — ручной запуск для легаси-стадии «Обучение начато» (доступ выдан до 10.12, стажировка нет);
kind запроса `internship` — для уже висящих запросов; тренерской кнопки нет.

Аналитика (10.12): `GET/POST /api/admin/analytics/requests?from=&to=` — «Запрошено/Выдано/Недобор» за период
(запрос автоматом из смен; POST `{date_from, date_to, issued, idempotency_key}` сохраняет выдачу, 422 `bad_issued`;
сфера: 0 — вся команда, иначе сеть актёра) · `POST /api/admin/team/{id}/analytics-exempt` `{on, idempotency_key}`
(право `work_status`, себе — можно) — «Не включать в аналитику» (в карточке с 25.12 — выключенное «Участвует в аналитике»): человек вне списка людей, итогов и экспорта.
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
`DELETE /api/admin/header-image` · `GET /api/media/header?v=…` (стабильный URL, `v` — 8 знаков sha256(file_id), сверяется с текущим; замена картинки меняет URL, старая ссылка — 403; кэш `public, max-age=31536000, immutable` — холодное открытие берёт шапку из кэша браузера; подпись exp не нужна, картинка общая для всех) ·
`GET/PUT/DELETE /api/admin/global-link` · `GET /api/reasons` · `POST /api/admin/media(/video)`.
Публичное: `GET /api/call?tel=+7…&name=…` (10.12: страница звонка для клиентов, которые глотают tel:-нажатие, —
большая кнопка «Позвонить» (Safari разрешает tel: только по явному нажатию) + автопереход для других браузеров;
номер — только `+` и 7–15 цифр, иначе 422 `bad_phone`; `no-store`. 11.12: необязательный `name` — имя человека
на странице (экранируется, ≤ 80 знаков, аватар с инициалами). 25.12 (ТЗ «Пешеходы» №16): оформление в дизайн-системе
приложения (DESIGN.md) — чернильная база, карточка, имя шрифтом Unbounded (`/fonts/…`), номер — обычная кликабельная
строка `tel:` с табличными цифрами (не синяя ссылка), главная кнопка «Позвонить» с SVG-иконкой, тёмная тема по системе;
кнопка «Вернуться в Telegram» — ссылка `tg://`, Safari открывает приложение).
Счётчики: `GET /api/admin/pending` (18.11: ключ `no_network` — сотрудники без сети, для владельца/админов; 18.12 — там же получившие доступ без сети, пока их не переведут в сеть). Экспорт: `POST /api/admin/export`.

> [!note] Новые эндпоинты — дописать в эту таблицу (регламент [[00 - Регламент документации]]).

## LADDER (01.12, этап 1 — [[24 - LADDER (статусы, LP, достижения)]])

Сотрудник: `GET /api/ladder/me` (статус, lp {total, protected, bonus}, требования следующего статуса, неделя,
предупреждения, исключения месяца, pending-рекомендации; **16.12**: `statuses` — каталог всех статусов
{status, norm, min_activity, min_total, protected, quality_max, opens_instructor}, `instructor_from`,
`instructor_request`, `can_apply_instructor`, `is_employee`) · `GET /api/ladder/me/history?period=week|month|all`
(статистика {awarded, deducted, net} + свои операции) · `GET /api/ladder/me/status-history` (без скрытых записей) ·
**16.12**: `POST /api/ladder/instructor-request` `{idempotency_key}` — заявка на инструкторство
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
Админ: `GET /api/admin/ladder` (право `ladder`; обзор людей и `ocr_budget` — сколько распознаваний осталось до перерыва, тот же объект, что в `GET /api/admin/payouts`; null, когда распознавание не настроено) · `GET /api/admin/ladder/recommendations?status=` ·
`POST /api/admin/ladder/recommendations/{id}/decide` `{approve, target_status?, reason?, idempotency_key}`
(повышение — на предложенный статус, 409 `lp_insufficient`; понижение — целевой ниже текущего) ·
`POST /api/admin/ladder/{uid}/exception` `{week_start, kind: excused|no_tasks, reason, key}` (409 `quota_exceeded`) ·
`POST /api/admin/ladder/ocr-photo[?confirm=1]` `{photos: [{data: base64, mime}], network_id?}` (1–3 скриншота качества →
`{rows, dropped, ocr_budget}`: строки с сопоставлением, в БД пишется только счётчик лимита — каждый скриншот тратит
распознавание из общего с фото ведомостями лимита; 409 `ocr_not_configured`; 409 `ocr_confirm` — скриншоты съедают
последние распознавания, нужно спросить; 409 `ocr_limit` — на столько скриншотов не хватает либо перерыв;
[[07 - Выплаты и реквизиты]], «Лимит распознаваний») · `POST /api/admin/ladder/week-source`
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
открыт и при защите лидерборда — защита закрывает Telegram-переход, а не просмотр достижений;
при `hide_names` имя анонимное «Сотрудник №N») · `GET /api/media/achievement/{id}?exp&sig&v`
(своя картинка достижения; `v` — версия от file_id, замена картинки меняет URL; версионированная ссылка —
кэш `immutable`, без `v` — 5 мин, чужая `v` — 403 `bad_link`). Счётчик `pending`: `achievement_claims`.
`GET /api/me`: `ladder_enabled`; `public_user`: `ladder_status`, `lp_total`. Счётчики `pending`: `ladder_promotions`,
`ladder_demotions`. Лидерборд и достижения — этапы 3–4.

## История изменений

История изменений вынесена отдельной страницей — [[История 18 - API справочник]]; новые записи пишутся туда, сверху.

