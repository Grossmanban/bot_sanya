# История 18 - API справочник

**Обновлено:** 2026-12-25 · **Исходники:** история изменений страницы [[18 - API справочник]]

История изменений страницы [[18 - API справочник]], вынесенная 2026-12-18 отдельной страницей, чтобы сама страница оставалась короткой и её можно было читать целиком перед задачей. Здесь — как менялась страница и устройство домена; действующее устройство описано на самой странице, при расхождении правдив код. Новые записи добавляются сюда, сверху (регламент — [[00 - Регламент документации]]).

## История изменений

- 2026-12-25 — хотфикс по слову владельца («Актуализация»): в справочник дописаны маршруты вкладки, которых в нём не было, — `POST /api/admin/onboarding/refresh/resend`, `POST /api/admin/onboarding/{id}/refresh-remind` и новый `POST /api/admin/onboarding/refresh/remind-overdue` («Напомнить просрочившим», все просрочившие одним запросом); в счётчиках `counts` указан `undelivered`.
- 2026-12-25 — ТЗ «Пешеходы»: новые маршруты `POST /api/admin/team/{uid}/refresh-username` и `remind-username` (право `profiles`), `POST /api/admin/team/{uid}/contact-request`, `GET /api/admin/team/{uid}/contact-requests`, `POST /api/admin/contact-requests/{id}/cancel` (право `contacts` — №6, №16); `POST /api/limit-requests` принял `point` (422 `point_required` при включённой настройке; `limit_requests.point` — миграция 95), `GET /api/schedule/week` несёт `point_required` (№12); `GET /api/me/contacts` несёт `replacement` и переводит заявку замены в «Ждёт номер» (`contact_requests` — миграция 96); `GET /api/me/payouts(/:id)` — история выплат сотрудника (№13); `GET /api/admin/analytics/efficiency` (№2); «Замеры» `/api/admin/work-checks*` (право `work_checks`, миграция 101) и напоминания (№10); черновик мастера `GET|PUT|DELETE /api/admin/payouts/draft`, фото черновика, «Переводы» `transfers`/`mark`/`unmark` (миграция 99), `lazy_rule` в предпросмотре, конвертация копилки `lazy-pool/convert` (миграция 98), `expected` при фиксации и 409 `calc_changed` (№15, №1, №7); магазин `/api/shop*` и начисления `/api/admin/shop/accrual*` (миграция 100, №11).

- 2026-12-25 — ТЗ «Меньше кнопок»: у маршрутов исключений (`schedule-exempt`, `assign-exempt`, аналитика) в скобках подписано, как настройка читается в карточке с 25.12, — «Отмечает график», «Участвует в распределении», «Участвует в аналитике»; сами маршруты, поля и события не менялись.

- 2026-12-25 (ТЗ «Пешеходы» №16) — `GET /api/call`: страница звонка переоформлена в дизайн-системе приложения (чернильная база, Unbounded для имени, номер — кликабельная строка `tel:` с табличными цифрами, кнопка «Позвонить» с SVG-иконкой, тёмная тема по системе); параметры и механика (автопереход, большая кнопка для Safari, `no-store`, 422 `bad_phone`) не менялись.

- 2026-12-25 (ТЗ «Пешеходы» №4) — `GET /api/media/achievement/{id}`: необязательный параметр `v` (версия от file_id картинки); чужая `v` — 403 `bad_link`; версионированная ссылка отдаётся с `Cache-Control: immutable`, без `v` — 5 мин как раньше. Фикс кэша при замене картинки достижения ([[История 24 - LADDER (статусы, LP, достижения)]]).

- 2026-12-19 (просьба владельца: снег отдельно от новогодней темы) — `GET /api/me`: поле `snow_enabled` — отдельный тумблер снега, не зависит от `festive_theme`; ключ `snow_enabled` (bool, 0) в `app_settings`, правится общим `PATCH /api/admin/settings` без миграции.

- 2026-12-19 — ТЗ 19.12: `volume_summary` в `GET /api/admin/day`, `/api/admin/raspred*`, `/api/admin/assign` (`limits.summary_for_ids`, сфера тренера + `team_requested/team_done`); pct-поля и `pending_fact`/`people` в днях недели, `week.pct_done`; руководитель получает цифры дней и при `team_limits_enabled=0`.

- 2026-12-19 — аудит 18.12: `POST /api/admin/day-actuals/since` (граница факта дня, раньше маршрута `{day}`), поле `since` в `GET /api/admin/day-actuals`; `manager_tg` в карточке онбординга (`training._placement`) — «Руководитель» открывает профиль в Telegram.

- 2026-12-18 — слияние финансов ТЗ 11.12 (этапы 2–7): добавлены маршруты модулей/режимов фонда, `POST /api/admin/finance/tasks/{id}/check`, `GET /api/admin/finance/analytics` и `export` (`report`), сборы (`/api/admin/finance/collections`, `/api/collections`), подписки (`/api/admin/finance/subscriptions`, `/api/subscriptions`, `/api/admin/subscription-delivery`).

- 2026-12-18 — этап 9 ТЗ онбординга (§16): 33 маршрута онбординга, `GET /api/training-day` и `GET /api/admin/team` разнесены по правам `candidates_view`, `training_assign`, `training_waves`, `training_confirm` и `registrations`.

- 2026-12-18 — этап 8 ТЗ онбординга (§12, §15): `start-training` и `stage` (этап 1) принимают `network_id` / `instructor_id` и коды отказа; в доске онбординга — `networks` и поля сети на карточке; новый `GET /api/admin/onboarding/{app}/history`; уточнён ключ `no_network`.

- 2026-12-18 — этап 7 ТЗ онбординга (§5): маршруты `POST /api/admin/training-waves/{id}/select` и `…/close`; в карточке волны — `options`, `seats`, у приглашения — `ended`; в `/api/me` кандидата — `training.training_confirmed_at`.

- 2026-12-18 — этап 6 ТЗ онбординга (§6): `rating` {score, hours, parts} в каждой анкете `GET /api/admin/onboarding`, в кандидатах мастера `GET /api/admin/training-waves/new` и в приглашениях `GET /api/admin/training-waves/{id}`; `sales` — в ответе списка онбординга и в материале мастера; порядок кандидатов мастера и списка `can` — по рейтингу (⭐ выше; прежде `can` шёл по времени ответа, мастер — новые сверху).
- 2026-12-18 — этап 5 ТЗ онбординга: маршруты `/api/admin/training-waves` (список, материал мастера, предпросмотр, карточка, отправка, повтор недоставленным), счётчик `counts.waves` в `GET /api/admin/onboarding`, поле `invitations` в карточке кандидата ([[10 - Обучение кандидата]]).
- 2026-12-18 — ТЗ онбординга, этап 4: `GET /api/training-day` и `PUT /api/admin/training-day` (список обучающих на дату; 422 `past_date`/`bad_recommended`/`bad_trainer`); необязательный `force` в `POST /api/admin/onboarding/{app}/training`, `POST /api/training/{app}/schedule` и `POST /api/admin/training-requests/{id}/decide` — без него при превышении рекомендуемой нагрузки 409 `trainer_overloaded` — [[10 - Обучение кандидата]].
- 2026-12-18 (просьба владельца голосом: индикация и защита лимита распознаваний) — `GET /api/admin/payouts` отдаёт `ocr_budget` (сколько осталось, резерв, перерыв и до какого времени); `POST /api/admin/payouts/parse-photo` получил параметры `confirm=1` (согласие на последнее распознавание) и `fresh=1` (не брать повтор фото из кэша), в ответе — `cached` и `ocr_budget`; новые ошибки 409 `ocr_confirm` (до перерыва не хватает, нужно согласие), 409 `ocr_busy` (это фото уже распознаётся), 429 `ocr_limit` (перерыв), 409 `ocr_not_configured`; `POST /api/admin/ladder/ocr-photo` — `confirm=1` и `ocr_budget` в ответе; `GET /api/admin/ladder` (обзор) отдаёт `ocr_budget` — строка счётчика над «Заполнить по скриншоту» (слово владельца «в ladder сделай»). Ошибка сервиса (`ServiceError`) отдаёт свои данные (`until`, `ocr_budget`) в теле ответа вместе с `detail` и `code`. Транспорт OpenAI-совместимого API исправлен: ответ читался без `await`.
- 2026-12-18 — ТЗ онбординга, этап 3: `GET`/`POST /api/admin/onboarding/refresh` («Актуализация»: `{pool, items, counts}`; `{ids, idempotency_key}` → `{sent, counts}`; 409 `not_asked`/`nobody`); `GET /api/admin/onboarding` — `counts.refresh` (просроченные) и в анкетах `refresh`, `reject_side`; `GET /api/me` — у кандидата `application.refresh` и `reject_side`; `POST /api/me/application` — ответ на просьбу (`done`, `refreshed_at`); `GET /api/me/referrals` — `declined` — [[09 - Рекрутинг и доступ]].
- 2026-12-18 — ТЗ онбординга, этап 2: `POST /api/admin/team/{uid}/delete` — только владелец (403 не-владельцу, и с выданным раньше грантом), 409 `linked` при неизвестной ссылке, состав записи `ACCOUNT_DELETED` (внутренний номер, статус, счётчики — без ФИО и Telegram ID); в `POST …/grants` перечислены все права, которые нельзя выдать (управляющие права LADDER, `finance`, `delete_accounts` — 422 `bad_capability`): раньше в строке были только `roles`/`grants` — [[03 - Роли и права]].
- 2026-12-18 — ТЗ онбординга (этап 1): `POST /api/me/application` («Обновить анкету» — та же запись); `POST /api/register` — блок опыта `exp_kind`/`exp_sphere`/`exp_people`/`exp_duration`; `GET /api/me` — `experience_directions`, у кандидата в `application` — `form`, `id`, `editable`, `updated_at`, `updated`; в анкетах `/api/admin/onboarding` и `/api/training` — те же поля опыта и `experience` — [[09 - Рекрутинг и доступ]].
- 2026-12-18 (чистка страницы, слово владельца 18.12) — из самой страницы сюда перенесены повествования о прошлых правках; страница теперь описывает только действующее устройство. Перенесено дословно, по разделам страницы:
  - **Профиль и доступ сотрудника**: «18.11: сам сотрудник больше не переключает — 403; персонал свой статус меняет» (в странице оставлено «сам сотрудник не переключает — 403», факт тот же)
  - **Админ: финансы владельца**: заголовок раздела был «## Админ: финансы владельца (11.12, ТЗ финансовой системы — [[28 - Финансы владельца]])» — обстоятельство «ТЗ финансовой системы» убрано, дата и ссылка остались; «**Контракт списков** (правки 11.12):» — ярлык события «(правки 11.12)» убран, сам контракт остался
  - **Админ: цели, события, сети**: «`all_people` переименован в «События и цели — вся команда»» (в странице оставлено «`all_people` — «События и цели — вся команда»»)
  - **Админ: онбординг и обучение**: «kind запроса `internship` остался для уже висящих запросов — тренерская кнопка убрана» (в странице оставлено «kind запроса `internship` — для уже висящих запросов; тренерской кнопки нет»)
  - **Админ: Алиса/Плюс, методички, рассылки, настройки**: ярлык события «хотфикс 10.12:» у `GET /api/media/header?v=…` — убран, действующий факт (стабильный URL, кэш, замена картинки меняет URL) остался
  - **LADDER**: «**16.12 (ТЗ заказчика)**: `POST /api/ladder/instructor-request` …» — обстоятельство «(ТЗ заказчика)» убрано, дата и эндпоинт остались; ярлык события «хотфикс 10.12:» у `GET /api/ladder/user/{id}/achievements` («открыт и при защите лидерборда — защита закрывает Telegram-переход, а не просмотр достижений») — убран, факт остался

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

