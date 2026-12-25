# Аудит ТЗ «Пешеходы — 17 доработок» (25.12.2026, ZCode)

Аудит кода на коммите `9186f6f` перед реализацией: что по каждой идее уже есть, что частично, что отсутствует, какие модули и данные затрагиваются. Прочитано кодом (пять проходов по репозиторию) и документацией Obsidian; ссылки `файл:строка` — на момент аудита. Порядок работ и решения по открытым вопросам — в конце ТЗ (`docs/tz-peshekhody-17.md`, §23).

| № | Идея | Статус на момент аудита |
|---|---|---|
| 1 | Налог на лень | см. §3 |
| 2 | Оценка эффективности | см. §3 |
| 3 | Онбординг и анкеты | см. §4 |
| 4 | Достижения (картинка) | **сделано и выложено 24.12** (`ba4dc13`) |
| 5 | Исследование Telegram Bot API | исследование — §6 (кода не требует) |
| 6 | Telegram username | см. §5 |
| 7 | Конвертация налога в штрафные единицы | см. §3 |
| 8 | Повторные напоминания об актуализации | см. §4 |
| 9 | Карточки и приглашения в онбординге | см. §4 |
| 10 | Контроль работы | см. §2 |
| 11 | Внутренний магазин | см. §1 |
| 12 | Заявки сверх дневного лимита | см. §4 |
| 13 | Профиль и финансовая аналитика | см. §1 (раскладка профиля тремя группами сделана 25.12, `3424f65`) |
| 14 | Повторные нарушения и рекомендации по штрафам | см. §5 |
| 15 | Мастер выплат, OCR и распределение переводов | см. §2 |
| 16 | Обзвон и контакты | см. §5 (страница звонка сделана 24.12, `ba4dc13`) |
| 17 | Обучение тренером без согласования | см. §4 |

---


---

## §1. Идеи №11 и №13 — внутренний магазин, профиль и финансовая аналитика

### Идея 11 — Внутренний магазин

**Статус:** частично — конвейер «проверенный период → принятое к оплате → начисление» для подписок уже есть; каталога с ценой в единицах, покупки и рыночной/внутренней цены нет.

**Код.** Таблицы: `subscriptions` (db.py:2918 — `price INTEGER CHECK (price>0)`, `currency TEXT DEFAULT 'RUB'`, `period_days 1..365`, `media` JSON, `delivery auto|manual`, `fund_percent`), `subscription_terms` (db.py:2953, версионные снимки), `subscription_members` (2962), `subscription_periods` (2978 — `price`, `fund_percent`, `terms_version`, `tx_id` замораживаются при создании), `subscription_history` (3005). Документация — docs/obsidian/30 («цена в рабочих единицах не поддерживается — фиксируется в рублях»). Бэкенд: fund_subscriptions.py — `_create_period` (446, путь выплаты пишет `deduction` через `finance.record` :457), `_activate_paid` (480: `awaiting_activation` при `delivery='manual'`), `_refund_amount` (491), `renew_due` (1160: автопродление; цена выросла → complete + `subscription_price_changed`), `grace_due` (→`unpaid`), `delivery_queue` (848: «только имя человека, название услуги и срок — без денег»), `add_media/remove_media` (862/885), `media_url` (249, подписанный `/api/media/subscription/{id}/{index}`, api.py:5703). Маршруты: api.py:5486–5560 (`/admin/finance/subscriptions…`, только владелец — `finance_owner = staff("finance")` :5099), сотрудник `/api/subscriptions…` (api.ts :253–269), выдача `/api/admin/subscription-delivery(/periods/{id}/activate)` api.py:5619/5625, право `subscription_delivery` (permissions.py:110). **Кто платит:** сотрудник — из своей выплаты (обязательство `deduction` с `link_kind='subscription'`, забирается мастером выплат, в том числе частично) или ручной перевод, подтверждённый владельцем; фонд получает `fund_percent` цены (`fund_accruals`, `event_key=subscription:{period}`; test_subscriptions.py:592–610). Возвраты приходят как `bonus` (fund_subscriptions.py:505–511). Админ-UI: frontend/src/components/admin/subscriptions/subscriptions-section.tsx (CRUD, медиа, версии; TERM_KEYS :54), subscription-delivery.tsx. Экрана каталога для сотрудника нет (только «Мои подписки», profile-screen.tsx:212). Уведомления: notify.py:674–746, `app_link(open=…)` notify.py:75. Тесты: backend/tests/test_subscriptions.py — 21 тест.

**Поведение.** Владелец создаёт подписку с ценой в целых рублях; версии условий снимают цену/период/оплату/возврат/выдачу и действуют только на будущие периоды. Сотрудник соглашается → строка периода замораживает `price` + `fund_percent` + `terms_version` и сразу создаёт обязательство-вычет для пути «из выплаты». Мастер выплат собирает его целиком или частично; `after_payout` (fund_subscriptions.py:1119) активирует период, когда `taken >= price` (автовыдача) или ставит `awaiting_activation` (ручная выдача). «Я оплатил» никогда не считается оплатой. Недостаточно выплаты → льготные дни, затем `unpaid` + уведомления. Продление — поминутно `renew_due`; очередь выдачи кормит держателей `subscription_delivery`.

**Зависимости.** `finance._taken` и мастер сравнивают рубли; обязательства в единицах должны замораживать `pieces × rate` при создании (как `record_fine`, finance.py:289). Валидатор `currency` отвергает не-RUB (`bad_currency`). Всё за `fund.enabled()`.

### Идея 13 — Профиль и финансовая аналитика

**Статус:** частично + дефект (показатель «Штук к оплате» показывается сотрудникам; истории выплат сотрудника и раздельного учёта налога/штрафов/покупок нет).

**Код.** «Штук к оплате» показывается сотрудникам: finance/money.tsx:207 (`SummaryCard`), данные `/api/me/finances` (api.py:2344) → `payouts.employee_view` (payouts.py:313: `to_pay_pieces`, `lazy_units` = `lazy_pool`) и `finance.employee_summary` (finance.py:85: `fine_units`, `bonuses`, `deductions`, `old_fines`). PenaltiesView: profile-screen.tsx:367–381. Ставки: pricing.py (DEFAULTS rate_base 120, rate_lazy 100, threshold 20), rates.py:262–283 личные (`user_rates`, `for_user`), блок «Ставки» profile-screen.tsx:218–234. Штрафы в единицах: finance.py:289 `record_fine` (pieces+rate заморожены), `for_employee` (finance.py:430: прячет рубли штрафов), `journal` (:137). Выплаты: `payout_batches` (db.py:446: период, `rates` JSON, медиа, колонки аннулирования), `payout_items` (460: `personal_volume`, `team_volume`, `base_calc`, `base`, `bonuses`, `fines`, `deductions`, `total`, `carried_debt`, `voided`, `lazy_units`, `lazy_before`, `rate_base`, `rate_lazy`), `payout_versions` (db.py:1351). % качества — не на выплату, а понедельно в `quality_marks` (analytics.py:114/140). Админ: `/admin/payouts` api.py:4970, `payouts.history` payouts.py:977, «Расчёт выплаты» payouts.py:1020. **Маршрута истории выплат сотрудника нет** (все `/me/*` GET: api.py:1768–2478). Аналитика: analytics.py `person` :223, `series` :276, произвольный период (api.py:3318–3356), `bounds` :339; пресеты analytics-section.tsx:33–40. Разделения «заработано / выплачено» в рублях для сотрудника нет. `finance.balance` (finance.py:68: бонусы − штрафы − вычеты) — только персонал; рублёвого баланса сотрудника по решению ТЗ 27.10 §19 нет.

**Поведение.** Вкладка штрафов показывает штрафные единицы, «Штук к оплате», «Налог на лень» (штуки копилки), бонусы и вычеты в рублях с оговоркой, что выплата может быть ниже. Подписочные вычеты — обычные строки `deduction` в журнале и уже смешиваются с «Вычетами».

**Зависимости.** Сотрудники по решению ТЗ 27.10 §19 не видят рублёвого баланса штрафов; `voided`/аннулирование нужно фильтровать в истории.

**Общее по §1.** Движок подписок — готовое шасси для магазина (версии условий, замороженные периоды, очередь выдачи, льготные дни, идемпотентность `fund._repeat`). Штрафы замораживают `pieces × rate` при создании — прецедент для «сохранить цену и формулу на момент покупки».

## §2. Идеи №15 и №10 — мастер выплат, OCR, контроль работы

### Идея 15 — Мастер выплат, OCR и распределение переводов

**Статус по частям:** черновик на сервере — **отсутствует**; OCR-механизм общий — **уже есть** (wizard + LADDER); OCR в аналитике — **отсутствует** (там фото нет вовсе); авто-обновление долгов/копилки при вводе — **уже есть**; серверная проверка перед фиксацией — **уже есть** (только в момент commit); разбивка тренерских — **уже есть** (3 вида); список переводов в Mini App — **частично**; разметка «Выплачено»/прогресс/undo — **отсутствует**; настраиваемость сообщения владельцу — **частично/дефект** (текст жёстко вшит).

**Код:** `backend/app/payouts.py`: `calculate` :329, `settle` :522, `commit` :747, `batch_by_key` :553, `edit` :856, `annul` :911, `batch` :954, `bank_text` :989–1003, `payout_math` :1006, `PayoutReport` :1176–1298, `personal_ledger` :1113, `commit_notice` :1373–1393; `backend/app/api.py`: preview :4845, notice-preview :4858, commit :4910, edit :4931, annul :4954, GET payouts :4970 (отдаёт `ocr`, `ocr_budget`), parse-photo :4976, `/admin/ladder/ocr-photo` :2589; `backend/app/db.py`: `payment_profiles`/`payment_profile_log` :430/438, `payout_batches` :446 (status CHECK `processed`→`processed,annulled` через `_widen_check` :1346–1350), `payout_items` :460 (`entered_amount/entered_units/voided/lazy_units/internship_units`), `payout_versions` :1351, `notify_broadcast_id` :1964. Фронт: `frontend/src/components/finance/payouts-section.tsx` — state мастера :133–189 (только `useState`), recalc+дебаунс 700 мс :232–264, кнопка «Пересчитать» :484, commit :274, OCR-оверлей «Распознаю фото…» :561–579, dialog `PhotoDialog` :705, `settleDebts` :828, строка с командными :970–977, `CommissionDays` :1051, `BatchView` :1177 + `groupByBank` :1266 (сумма по банку есть; кнопок «копировать номер/сумму», статуса «Выплачено», прогресса нет — только «Список для банка» в буфер :1204). Общий OCR: `backend/app/ocr.py` (`parse_photo` :728, `match_rows` :410, `_score` :369, кэш 30 мин по sha256+сеть :737/450, бюджет `_enter/_give_back/budget` :577–642), UI-индикаторы общие `frontend/src/lib/ocr.ts` (`ocrLine`, `budgetOf`) — используются в payouts-section.tsx:179 и ladder-section.tsx:339. Сообщение владельцу: `notify.py::payout_committed` :2738 (архив «💸 ВЕДОМОСТЬ ЗАФИКСИРОВАНА…», Excel `export.payout_xlsx`, `send(actor, bank_text)`), вызов `api.py:4918`.

**Текущее поведение.** Серверного черновика нет: мастер живёт в React-состоянии (поля 133–189: title/from/to/rates/amounts/include/report/photoPicks), закрытие вкладки или рефреш теряет всё, кроме результата OCR — сервер кэширует фото на 30 мин по sha256 и отдаёт `cached:true` (ocr.py:737–751). Фиксация — единственная точка записи: `commit` (payouts.py:747) в одной транзакции пересчитывает строки (`calculate(show_blocked=True)`), валидирует суммы (`_require_amounts` :653), реквизиты (`_check_rows` :628), пересечения периодов (`_overlap` :559), пишет batch+items, гасит долги `settle_txs` (offset + partial с `TX_PARTIAL`), списывает копилку, закрывает стажировки, распределяет `paid_volume`, пишет снапшот `rates/summary/proof_media`; идемпотентность — `event_logs.idempotency_key`, повтор возвращает ту же выплату без повторной рассылки (`batch_by_key` :553, api.py:4916). Предпросмотр (`/admin/payouts/preview`, everyone=True) уже пересчитывает всё живое: штрафы/вычеты приходят в строке как `open_debts`, копилка считается на `max(date_to, сегодня)` :348, клиент дублирует логику `settleDebts` и шлёт preview каждые 700 мс — «Пересчитать» остался как принудительный ре-ран. Разбивка тренерских хранится в `commission_detail` {volume, rate, amount} и `team_volume`, показывается строкой «Команда: N шт. × R ₽ = S ₽ (лестница…)» (payouts-section.tsx:970–977); полная расшифровка «🧮 РАСЧЁТ ВЫПЛАТЫ» (`payout_math`) уходит **только в архив**, персональный отчёт `PayoutReport` — каждому участнику по шаблону `payout_paid` (редактируемый). После фиксации владельцу: рассылка с жёстким текстом «‼️ За период с…» (`commit_notice` :1386, переключатели notify/notify_all), Excel и `bank_text` — тексты не редактируются и не отключаются (только `notify`). Mini App уже показывает группы по банкам с суммой (BatchView :1238–1261), но без кнопок копирования по номеру/сумме, без «Выплачено», без истории отметок — `payout_items` не имеет колонки статуса оплаты; единственная «оплата вручную» — флаг `money_sent` при аннулировании.

**План-минимум.** Миграция: `ALTER TABLE payout_items ADD COLUMN pay_status TEXT CHECK (pay_status IN ('pending','paid','unpaid')) DEFAULT 'pending'`, `paid_at`, `paid_by`, + журнал `payout_pay_log` (undo = запись, не удаление); роуты `POST /admin/payouts/{id}/items/{item_id}/pay` и `/unpay` (ключ идемпотентности, право `money`), расширенный `payouts.batch()` отдаёт статусы и прогресс по банкам; фронт — расширить `BatchView` (кнопки Copy на телефон/сумму — паттерн `navigator.clipboard` из :1205, отметка «Выплачено», счётчики «осталось N»). Черновик: таблица `payout_drafts (id, actor, state JSON, updated_at)` + `POST/GET/DELETE /admin/payouts/draft` (upsert по актёру), в Wizard — сохранение состояния с дебаунком и восстановление при mount; OCR-результат кладётся в draft (фото — file_id через существующий `POST /admin/media`). Флаг `payout_notice_enabled`/текст в `app_settings` SCHEMA + `commit_notice` читает его. Разбивка: переиспользовать `payout_math` — отдать его же блоки в API wizard (`GET /admin/payouts/{id}/math`).

**Зависимости и конфликты.** Ручные суммы + `_overlap` не дают «частичной выплаты» на подмножество банков — отметки «Выплачено» не должны спорить с `edit/annul` (при новой версии сбрасывать `pay_status`); черновик конфликтует с `lazy_pool`/`open_debts`, которые считаются на «сегодня», — черновик хранит только суммы и галочки, не результат расчёта.

**Вопросы кода не отвечает:** фиксировать выплату до или после переводов; должен ли «Выплачено» менять деньги; что делать с черновиком при смене реквизитов/блокировке человека между сессиями.

### Идея 10 — Контроль работы по скриншотам

**Статус:** распознавание «ФИО+объём со скриншота» — **частично** (есть только карьерный OCR с done/published/quality, без времени); сверка с графиком/ед-час — **частично** (готово для отчётов смен, не для скриншотов); накопительный результат/прирост, история замеров, ручная коррекция — **отсутствует**; напоминания о промежуточных скриншотах — **отсутствует** (инфраструктура есть); карточка с контактом — **уже есть**; автосбор через авторизованный TG-аккаунт — **отсутствует** (в коде ничего).

**Код:** OCR-база: `ocr.py` `parse_career_photos` :841, `parse_career_report` :771 (CAREER_PROMPT :760), `merge_career_rows` :812 (суммирует done по человеку между скриншотами — приростов нет), маршрут `/admin/ladder/ocr-photo` api.py:2589; тот же лимит/кэш. График/время: `shifts.start_time/end_time` db.py:38–39, `reports.shift_start` + `submitted_at`; ед/час — `analytics._productivity` analytics.py:74–102 (`fact ÷ (сдача − start − tolerance)`, защиты no_start/manual/before_start/non_positive), настройка `analytics_tolerance_hours`; пресеты в `app_settings.py` SCHEMA :41, PATCH `/api/admin/settings`; UI настроек `settings-section.tsx` + `settings-groups.ts`. Планировщик: `jobs.py::tick` :50 (`daily(name, enabled, at, fn)` с claim в `job_runs` :36), `fact_requests` :385, `report_reminder` :401; получатели — `notify.to_admins` :1887, `to_managers` :1909, `staff_notice` :1868 + очередь сводки `notify_queue`/digest. Фото+подтверждение: `events.submit` events.py:706 (photo required, `_seen` по ключу, попытка N), `review` :731; отчёты смен: `reports.submit` :222 (факт+скриншот, попытки, review, `fact_volume` пишется только после аппрува). Дубликаты фото: sha256-детект только у «Алисы» (alice.py:518); у events/reports/OCR кэша по фото нет сквозной защиты повторной отправки того же скрина. Контакты: `contacts.py`, `calllist.py`, `Notifier.person_link`, `contacts_requested`. Userbot/telethon/pyrogram — в коде нет.

**Текущее поведение.** Единственный OCR объёмов — карьерные скриншоты LADDER: модель возвращает {name, done, published, quality}, строки сопоставляются команде тем же `match_rows`, объёмы **складываются** между 1–3 скриншотами (`merge_career_rows`) — семантики «замера» и прироста нет; ничего не пишется в базу автоматически — результат подтверждает человек. Времени на скриншоте нет вовсе; сверка «смена с 14:00 → скрин 16:00 → 10 ед/ч» реализована только для отчётов смен в `analytics._productivity` (начало = `shift_start`, сдача = `submitted_at` последней попытки, погрешность минусуется, некорректные смены помечаются `invalid`). События дают готовый паттерн «скриншот → модерация → зачёт» с идемпотентностью, но не считают прирост и не привязаны к графику. Напоминания строятся на `jobs.tick` + `app_settings`; шагов «промежуточный скриншот каждый час» и «финальный скриншот» нет. В карточке сотрудника есть профиль, статистика и механизм контактов/обзвона — кнопки звонка в карточке нет.

**План-минимум.** Миграция: таблица `work_checks (id, user_id, shift_id NULL, taken_at, photo_file_id, ocr_name, ocr_value, value, cumulative INT, delta INT, confidence REAL, status CHECK pending_review/confirmed/rejected/corrected, reviewed_by/at, corrected_by/at, photo_sha256 UNIQUE)`; хэш через `hashlib.sha256` (паттерн alice.py:436) — защита повторов; OCR — новый промпт рядом с CAREER_PROMPT, тот же лимит и `match_rows`; сверка — переиспользовать `reports.shift_start` + логику `_productivity` (порог «сомнительно» = отклонение от ед/час или время вне смены → `pending_review`). Прирост — сравнение с предыдущим подтверждённым замером дня. Напоминания: 2 настройки SCHEMA (`work_check_interval_min`, `work_check_final_time` + получатели), шаг в `jobs.tick`, рассылка `to_admins/to_managers`. Роуты: `POST /work-checks`, `POST /admin/work-checks/{id}/review|correct`.

**Зависимости.** Лимит OCR общий с мастером (1400/сутки на бою); статус замера не должен менять `fact_volume` смен (иначе ломает `_productivity`, недели LADDER и выплаты); конфликтует с отчётами смен — замер ≠ отчёт.

**Вопросы:** чей замер официальный — скриншот или отчёт смены; кто подтверждает сомнительные; писать ли прирост в факт дня.

**Общее по §2.** Идемпотентность через `event_logs.idempotency_key` покрывает почти всё. Сюрпризы: (1) `point_stats.py` — статистика **точек**, не баллов; (2) `bank_text` и Excel жёстко шлются в личку при каждой фиксации без флага; (3) «Пересчитать» уже избыточен (автопревью 700 мс); (4) состояние OCR-лимита переживает рестарт (`raw:ocr_usage`), но `ocr._cache` — в памяти процесса: черновик хранить надо в БД; (5) тесты `test_ocr.py`, `test_ocr_limit.py`, `test_payouts_manual.py`, `test_payout_hotfix.py`, `test_payout_report.py`, `test_payout_notify.py`, `test_payout_clawback.py`, `test_analytics.py` уже покрывают правила расчёта и лимиты OCR; стендовая заглушка OCR — `backend/scripts/stand.py:904+`, `STAND_OCR`, маршрут `/stand-ocr/chat/completions`.

---

## §3. Идеи №1, №2 и №7 — налог на лень, оценка эффективности, конвертация налога

### Идея 1 — Налог на лень

**Статус:** частично — модель в коде принципиально иная, чем в ТЗ.

**Код.** Формула копилки: `payouts.lazy_pool` — `backend/app/payouts.py:248-274`; правило v2: `s.fact_volume < порог OR s.fact_volume < s.volume (запрос)`, строго `<`; командный гейт: `da.actual * 100 >= team_plan * (100 - tol)` — **включительно** (ровно 95% = выполнено, `test_lazy_rule_v2.py:54 test_team_issuance_tolerance_boundary`). Настройки: `backend/app/app_settings.py:65-70` — `rate_base`="120", `rate_lazy`="100", `lazy_threshold`="20" (шт., 0 = не применять), `lazy_day_tolerance`="5" (проценты командного допуска); `backend/app/pricing.py:30-35` `calculate_rate`, `is_lazy`. Момент начисления — не планировщик и не решение по отчёту: пул считается на лету по `shifts` (`report_state='approved'`, `fact_volume`, `training=0`) при каждом расчёте; задним числом внесённая выдача (`day_actuals`) доначисляет день. Таблицы нет — пул всегда вычисляется; списание фиксируется в `payout_items.lazy_units / lazy_before / rate_base / rate_lazy` (`db.py:902-905`); `users.lazy_exempt` (`db.py:644`); границы `raw:lazy_pool_since`, `raw:lazy_pool_since:{user_id}`, `raw:lazy_rule_v2_since` (миграция 73, `db.py:2185-2194`). Списание при выплате: `split_lazy` `payouts.py:304-310` — `min(P, L)` штук по `rate_lazy`, остальные по `rate_base`; «сначала налог, потом штрафы» (`payouts.py:399-414`); чек: `payouts.py:1027-1030, 1148-1154`. API: `GET /admin/lazy-history`, `POST /admin/lazy-pool/reset`, `POST /admin/lazy-pool/reset-user` (`api.py:4876-4897`); `lazy_pool` в `/admin/team` (`api.py:2730`) и `/admin/finances` (`api.py:3905`). UI: `admin/team-section.tsx:1486-1508` (тумблер exempt + пул), `finance/finance-section.tsx:116,143,335` (копилки, «Обнулить»), `finance/payouts-section.tsx:829` (налог в штуках и ₽), `finance/money.tsx:214` (сотрудник — только штуки), `schedule/day-sheet.tsx:542`, `settings-section.tsx:688-731` (RatesCard), `lib/settings-groups.ts` группа `money`. Тесты: `test_lazy.py`, `test_lazy_rule.py`, `test_lazy_rule_v2.py`, `test_lazy_pool_user.py`, `test_underwork.py`.

**Текущее поведение.** День одобренной смены добавляет **все принятые штуки дня** (`fact_volume`) в копилку L, если факт **строго меньше** порога (20 шт.) ИЛИ строго меньше своего запроса, И команде выдали ≥ (100 − `lazy_day_tolerance`)% плана дня (95% по умолчанию, граница включительная). Нет внесённой выдачи — день не копится. При выплате `min(штук, L)` оплачиваются по `rate_lazy` (100 ₽), остальные по личной `rate_base` (120 ₽): «налог» = недоплата 20 ₽/штука. Мультипликатора нет. Допуск один — командный (глобальная настройка), индивидуального процента недобора нет. Недобор относительно запроса считается отдельно: `analytics.underwork` (`analytics.py:181-222`, `shortfall = plan − fact`, только при командной выдаче ≥ плана) — отчёт, не налог.

**Зависимости.** `finance.py:178` и `payouts.py:390,403` считают старый пул; тренер/инструкторские комиссии (`trainer_commission`) и запрет для стажёров (`payouts.py:370,403`); история `lazy_history` (`payouts.py:277-301`); редактирование/аннулирование выплаты возвращает штуки (`payouts.py:813-930`).

### Идея 2 — Оценка эффективности

**Статус:** частично — вся метрика есть, оценки нет.

**Код.** `analytics.py`: `person` (223), `series` (276), `team` (414) с `totals/weekdays/problems`, `trends` (516), `bounds` (339), `quality_marks` (114, 140), `underwork` (181); константы `PROBLEM_PCT=70, PROBLEM_FINES=1000, PROBLEM_UPH=3` (362-364) — вшиты, не настройки. ед/час = факт ÷ (время сдачи отчёта − начало смены − `analytics_tolerance_hours`), защиты `no_start/no_report/manual/before_start/non_positive` (`_productivity`, 74). % выполнения = `Σfact / Σvolume × 100`; периоды день/неделя/месяц/диапазон/всё время; экспорт `export.analytics_xlsx`; доступ — capability `analytics`, `users.analytics_exempt` (миграция 74). Точки: `point_stats.py` — автооценка точки по weekday за 90 дней (`auto_rating`:101, настройка `points_auto_rating`); надбавка за точку `points.bonus` (миграция 53, `db.py:1662-1674`, `services.py:1964-1985` — ступени «от N штук → R ₽» + дни недели); коэффициентов сложности/новизны точки нет. LADDER (`ladder.py`): статусы BROKE→PRIME (21-25), недельные метрики `ladder_weeks` (`week_stats`:62 — done/plan/fulfillment/pct брака), рекомендации (`recommendations_for`:142, `_suggest_demotion`:137), job `ladder_weekly` понедельника 09:00 (`jobs.py:96-98`), подтверждение `decide_recommendation` (314), исключения (235), лидерборд (548). Заявка на инструкторство — `ladder_instructor_from` (654), таблица requests — испытательного срока/оценки кандидата-инструктора нет (`rating.py` — рейтинг анкет, не эффективности). Дуэли/достижения/LP — отдельные контуры (`lp.py`, `achievements.py`, `detect` каждые 5 мин, `jobs.py:104-108`).

**Текущее поведение.** Метрика ТЗ (запрос, факт, принятые штуки, ед/час, % выполнения, динамика) уже есть за произвольный период, но это пассивный отчёт: нет уровней/весов/скоринга, нет настраиваемых порогов, нет нормы ед/час на человека, нет учёта часов команды, нет розыгрышей за скорость. Командное послабление в налоге уже есть — в обратную сторону: при выдаче < 95% плана дня день не копится **никому**, при ≥ 95% — индивидуально.

**Зависимости.** `ladder_enabled=0` по умолчанию; `analytics_exempt`/`rating_exempt`/`fines_exempt`; ед/час ломается на ручных отчётах (`invalid`); смены без `start_time`; переработка LADDER затрагивает `test_ladder_*` (6 файлов).

### Идея 7 — Конвертация налога в штрафные единицы

**Статус:** отсутствует (инфраструктура готова).

**Код.** Штрафные единицы: `financial_transactions.pieces / rate / linked_tx_id` (`db.py:649-651`, таблица `db.py:350-376`); `finance.py:16-17` («units × персональная ставка на момент, `amount` держит рубли»), `MAX_UNITS=1000` (49), `unit_rate` = личная `rate_base`, иначе общая (282-286), `create_fine_units` (292-296: `amount = units × rate`, ставка фиксируется). Источники: manual/report/no_show/review_fine/broadcast/duel…; статусы draft→pending_admin_approval→active→paid/offset/cancelled. Сотрудник видит единицы без рублей (`api.py:2349`, `finance.py:17`); вычет в штуках `piece_deduction` (`finance.py:630-635`, `api.py:3861`) — «никогда по ставке лени» (`finance.py:655`); клобэк штрафа за выплаченный день — `finance.py:325-355`. Конвертации налога в штрафные единицы нет. Preview мастера: `POST /admin/payouts/preview` (`api.py:4845-4857`). Тесты: `test_fines_exempt.py`, `test_report_review_fine.py`, `test_payouts_manual.py`, `test_payout_clawback.py`, `test_money_guards.py`.

**Текущее поведение.** Налог — штуки-копилка, списывается только снижением ставки при выплате; штрафы — отдельная таблица со своими единицами по ставке человека на момент создания. Пересечений и двойного учёта нет, но и моста нет. Иллюстрация ТЗ сходится с числами системы: 60 шт. × (120 − 100) = 1200 ₽ ÷ 120 ₽ = **10 штрафных единиц**, то есть `налог_штуки × (rate_base − rate_lazy) ÷ unit_rate` — денежный эквивалент недоплаты в полных ставках.

**Зависимости.** `lazy_pool` вычисляется запросом — списание вне `payout_items.lazy_units` требует в расчёте пула новой таблицы списаний; штрафные единицы гасятся выплатой (`_open_money`, `payouts.py:170`); уведомления о штрафе (`notify.fine_requested`).

**Общее по §3.** «95% команды» — уже настройка `lazy_day_tolerance` (по умолчанию 5%), граница включительная. Налог — чистая функция от `shifts`/`day_actuals` на момент чтения, в базе его нет: упрощает идею 1, усложняет идею 7. Уведомлений о налоге нет. Все пороги аналитики и нормы LADDER — константы в коде. Любая новая списываемая сущность обязана поддерживать ритуал «правка/аннулирование выплаты возвращает штуки» (`payouts.py:813-930`).

---

## §4. Идеи №3, №8, №9, №17 и №12 — онбординг, актуализация, карточки, обучение, заявки сверх лимита

### Идея 3 — Онбординг и анкеты

**Статус:** частично (доставка — частично/дефект; удаление анкеты — отсутствует).

**Код.** Таблица `applications` — db.py:825-863; миграции: `hidden_at` (mig 50, db.py:1584), `ref_hidden_at` (51), `refresh_*` + `reject_side` (db.py:2703-2711), `exp_*` (`_application_experience`, db.py:2680). FK на applications: `training_requests` (db.py:1154), `training_cancellations` (1184), `candidate_messages` (1191, колонка `delivered`), `training_invitations` (2757); внутренние: `user_id`, `referrer_id`, `trainer_id`, `stage1/2_bonus_tx`. Скрытие: `POST /admin/onboarding/{id}/hide` (api.py:4259) → `recruiting.set_hidden` (recruiting.py:321) — только для `done`. Удаления одной анкеты нет; образец безопасного удаления — `svc.delete_account` (services.py:825-955), тест `test_account_delete.py:374`. Доставка: `Notifier.send` (notify.py:571-603) возвращает bool, ловит `TelegramAPIError` одной кучей; `refresh_request` (notify.py:1326) — результат не сохраняется (api.py:4215-4219 только счётчик `sent`); волны хранят `training_invitations.delivered` (waves.deliver waves.py:216-240, счётчики `_tally` :576-585); `candidate_messages.delivered` пишется для сообщений тренеру/пригласившему (training.py:551); рассылки — `broadcast_deliveries` (notify.py:806).

**Поведение.** Анкета — строка `applications`, статусы `new→scheduled→internship→done`, `rejected`, `returned`; «архив» — только `hidden_at` у завершённых. При отправке актуализации факт доставки теряется: `refresh_state='pending'` ставится до отправки, и 48-часовой таймер идёт, даже если Telegram не смог написать; «недоставлено» в счётчиках RefreshPanel нет.

**План.** (1) Колонка `applications.refresh_delivered` (0/1), в api.py:4215 сохранять результат `notifier.refresh_request`; чип «Не доставлено · N» в `RefreshPanel` (onboarding-section.tsx:312) и повтор недоставленным по образцу `waves.resend`. (2) Удаление анкеты — архивирование (решение — §23 ТЗ): статус/флаг «удалена» с журналом, физически не удалять: FK `training_cancellations.invitation_id`, бонусы пригласившему `stage1_bonus_tx`.

### Идея 8 — Повторные напоминания об актуализации

**Статус:** частично (одно напоминание есть; повторных, счётчика и истории периодов нет).

**Код.** Создание — `recruiting.send_refresh` (recruiting.py:462-487: `refresh_state='pending'`, `refresh_sent_at`, сброс `refresh_reminded_at/refresh_overdue_at`, идемпотентность, 409 `not_asked`/`nobody`); таймер — `recruiting.refresh_due` (recruiting.py:489-510, шаг `refresh_due` 30 с), настройки `reply_reminder_hours=24` / `reply_overdue_hours=48` (app_settings.py:97-98); колонки `refresh_state/sent_at/reminded_at/overdue_at/refreshed_at` (db.py:2703-2711); отображение — `refresh_view` (recruiting.py:439-460), `refresh_counts` (:429), `RefreshPanel`/`RefreshRow` (onboarding-section.tsx:312, 520); бот — `refresh_request`/`refresh_reminder` (notify.py:1326, 1334); завершение — `recruiting.update` ставит `done` + `refreshed_at` (recruiting.py:371), строка истории history.py:103.

**Поведение.** Просьба идёт один раз; планировщик шлёт ровно одно напоминание через 24 ч и через 48 ч ставит `refresh_overdue_at`. Повторно попросить того же нельзя: `refresh_pool` требует `refresh_state IS NULL` (recruiting.py:413-420).

**План.** Миграция: `applications.refresh_remind_count`, `refresh_delivered`; таблица `refresh_history(id, application_id, sent_at, reminded_at, remind_count, overdue_at, outcome, closed_at)`; в `refresh_due` — повторное напоминание (интервал = `reply_reminder_hours`, максимум N, по умолчанию 3); кнопка «Напомнить ещё» в `RefreshRow` (снять условие `refresh_state IS NULL` для `pending`); при повторе — сдвиг `refresh_overdue_at` (таймер просрочки), `refreshed_at` не меняется. Тест `test_questionnaire_refresh.py:89` зафиксирует «одно напоминание» — обновить.

### Идея 9 — Карточки и приглашения в онбординге

**Статус:** «уже есть» (карточка, история, счётчики) / «частично» (фильтрация по статусам).

**Код.** Карточка — разворачиваемая `Candidate` в списке (onboarding-section.tsx:547-861): ФИО, возраст, метро, `@username`/`telegram_id` (recruiting.view recruiting.py:564-605), `referrer_tg/trainer_tg`, `contact_manager/contact_answer`, опыт, рейтинг, `refresh`, `progress`, `earlier`; `training.extra` (training.py:239-264) добавляет `messages`, `requests`, `invitations`; история `GET /api/admin/onboarding/{id}/history` (api.py:4197) → history.py:29-78. Карточка есть на всех вкладках независимо от ответа на приглашение. Счётчики: `recruiting.counts` + `refresh.overdue` + `waves.pending_choices` (api.py:4183); чипы волны «Я могу/Я не могу/Без ответа (просрочено)/Отправляется/Не доставлено/Выбрано» — `WaveChips` (waves-panel.tsx:118-131) — статические `<span>`, клик-фильтрации нет. Фильтры — `training/candidate-filters.tsx` + чипы ⭐/«Ответственные» (onboarding-section.tsx:126).

**План.** Без новых таблиц: `WaveChips` — кнопки-фильтры списка; карточка уже открывается из любого списка, фильтры живут в родителе и не сбрасываются.

### Идея 17 — Обучение тренером без согласования

**Статус:** дефект (гранты игнорируются при старте) + отсутствует тумблер.

**Код.** Запрос создаёт `training.create_request` (training.py:889-936): право проверяется как `app["trainer_id"]==user["id"] and has_access(conn, user)` (training.py:916-917), где `has_access` (:296-303) = «назначен тренером» ИЛИ строка `training_access` — capability не проверяется вовсе. Маршрут тренера `POST /api/training/{id}/request` (api.py:4493-4497) всегда шлёт `training_request_created` держателям `training_confirm` (notify.py:1507-1524). Решение — `training.decide` (training.py:951 `perms.can(actor,'training_confirm')`), одобрение `start` → `training.start` (training.py:778, `_load(…,'training_confirm')`:787). UI тренера всегда «запросом: решает администратор» — `frontend/src/components/training/training-screen.tsx:58-59, 141-144`; кнопки бота `trq:` — bot.py:888-912. Гранты: permissions.py — `CAN` (61-122), `GRANTABLE` (128), `GRANT_IMPLIES` (138-145), `GRANT_CATALOG` (171), `can` (204-213); выдача `svc.set_grants` (services.py:676), `POST /api/admin/team/{id}/grants`, UI «Личные разрешения» — team-section.tsx:1281.

**План.** Новый capability `training_autostart` в `CAN` ({OWNER, ADMIN}), `GRANTABLE`, запись в `GRANT_CATALOG`, `GRANT_IMPLIES: registrations → training_autostart`; в `create_request` для `kind='start'`: если `perms.can(user,'training_autostart')` — сразу `training.start`, без запроса; в `training-screen.tsx` — ветка по capability. Тумблер выдаётся владельцем/админом через существующие «Личные разрешения». Тесты: `test_onboarding_rights.py:186,219`.

### Идея 12 — Заявки сверх дневного лимита

**Статус:** «уже есть» после d1e9e90 (доступность, уведомление, подтверждение) / «частично» (точка, кнопка на неполном дне, вводящие в заблуждение тексты).

**Код.** `limits.create_request` (limits.py:276-306) — полнота дня не требуется; требует `team_limits_enabled` (409 `limits_off`), будущую дату в окне записи, объём 1..MAX, одну pending на (user, date). Уведомление: api.py:2397-2400 → `notifier.limit_request_new` (notify.py:2163-2184) через `to_managers` (:1909-1924) с кнопками `lim:ok|no` (bot.py:338-360; `limits.decide` limits.py:339: `can('settings') or manages(actor, requester)`). Подтверждение сотруднику — request-sheet.tsx:62-77 «Запрос отправлен!…»; хотфикс — day-sheet.tsx:184-189. Точки в заявке нет, настройки нет. «Обратитесь к руководителю» в коде нет — остались «Связаться с администратором» и статические тексты RequestSheet «лимит уже заполнен» (request-sheet.tsx:83, 106 — врут на неполном дне).

**План.** (1) Кнопка «Запросить разрешение» при любом состоянии дня, а не только после 409; нейтральные тексты RequestSheet. (2) Настройка `limit_request_point` (bool, выкл. по умолчанию), колонка `limit_requests.point`, пикер в `RequestSheet`, 422 `point_required`. (3) Держатели гранта `schedule` — в получатели уведомления. Тест `test_improvements_wave2.py::test_request_allowed_on_nonfull_day_when_volume_exceeds_remaining` остаётся в силе.

**Тесты по §4.** `test_questionnaire_refresh.py`, `test_training_waves.py`, `test_training_select.py`, `test_training_day.py`, `test_onboarding_rights.py`, `test_limit_request_managers.py`, `test_limits_history.py`, `test_recruiting.py`, `test_onboarding_placement.py`, `test_account_delete.py`, `test_grants.py`, `test_granular_grants.py`.

**Общее по §4.** Пять идей опираются на три механизма доставки (waves `delivered`, `candidate_messages`, `broadcast_deliveries`). `training_requests` не запрещает решающему быть инициатором — держатель гранта уже может одобрить свой запрос. `Notifier.send` ловит все ошибки Telegram одним `TelegramAPIError` — «кто заблокировал бота» без разбора `exc` не определить.

---

## §5. Идеи №6, №16 и №14 — username, обзвон и контакты, повторные нарушения

### Идея 6 — Telegram username

**Статус:** частично — обновление есть неявно, подсветки и ручного обновления нет, ссылки по ID уже безопасны.

**Код.** Хранение: `users.username` (db.py:19); обновление `svc.touch_username` services.py:238-241 (UPDATE только при изменении). Вызовы: `/start` bot.py:193; ensure админа bot.py:188; **каждый запрос Mini App** api.py:1593 (`current_user` → `touch_username(tg["username"])`). Обработчика ChatMemberUpdated и админского маршрута обновления нет. Ссылки в бэкенде: notify.py:55-67 — `mention()` `tg://user?id=`; `person_link()` t.me при username, иначе mention + «(без username, ID…)»; кнопка карточки api/notify.py:1991; `/profile-link` api.py:1828. Ссылки во фронте: `openProfile` lib/telegram.ts:115-124 (t.me при username, иначе шторка `ProfileFallback`); components/profile-fallback.tsx:22; используется в team-section.tsx:478/969, call-list-section.tsx:454, waves-panel, onboarding, analytics, networks, broadcast-section.tsx:785-786. «Без username»: team-section.tsx:112, 232, 475 (`ID {telegram_id}` вместо @name); profile-screen.tsx:140. Списка людей без username и кнопки «Обновить юзернейм» нет.

**Поведение.** Username пишется при регистрации (services.py:291) и молча поправляется при каждом `/start` и открытии Mini App. Кто давно не открывал — хранит устаревшее значение. Ссылки персонала идут через `openProfile`/`person_link`: неверный username даёт «пользователь не найден», без username — запасной вариант по ID. Список «Команды» показывает `ID 123` серым, без подсветки и фильтра.

**План.** Без новой таблицы: подсветка и фильтр «без username» в «Команде» (данные `username` уже есть в `GET /admin/team`); `POST /api/admin/team/{id}/refresh-username` через Bot API `get_chat(telegram_id)` и `touch_username`, право `profiles`; событие журнала; кнопка в шапке карточки; напоминание человеку «установите username» через notify.

**Ограничения.** Для `get_chat` бот должен иметь чат с человеком; `broadcast-section.tsx:785` строит `t.me/`-ссылку до `openProfile` — единственное место вне общего помощника.

### Идея 16 — Обзвон и контакты

**Статус:** в основном «уже есть»; не хватает звонка из карточки (частично) и «Запросить замену номера» со статусами и историей; единый источник номера уже соблюдается.

**Код.** contacts.py; таблицы `user_contacts` (db.py:2092-2100, `position` 0 = основной), `call_log` (db.py:2102-2112, `cleared_at` — миграция 71), заявки в общей `profile_requests kind='contacts'` (db.py:2090, 1232-1243). Состояния: contacts.py:111-123 (`complete/incomplete/pending/rejected`); обязательность contacts.py:8-9, напоминание через `profiles.needs_reminder`. Кто подтверждает: profiles.py:214-219 (`_may_decide` — `can(actor,"contacts",target)`); capability `contacts` — owner/admin/trainer/instructor (permissions.py:91), тренер/инструктор — через `manages` (permissions.py:44-57). Прямая запись руководителя: contacts.py:168-185 (`admin_save`). Единый источник — `user_contacts`, читается через `contacts.map_of` (calllist.py:80), ContactsBlock (team-section.tsx:1120-1188), карточка «Изменения профилей» (team-section.tsx:977-983). Обзвон: calllist.py:33-40 `audience()`; `/api/admin/call-list` api.py:4102; старт/результат/история/«Попросить номер» api.py:4110-4150; «Попросить номер» calllist.py:160-183 (пауза 10 минут через `CONTACTS_ASKED`); notify `contacts_reminder` notify.py:1734. Страница звонка: api.py:4589-4654 `GET /api/call?tel=&name=` — публичная, без подписи (422 `bad_phone`). Карточка человека: в шапке только «Открыть профиль в Telegram»; телефоны — на вкладке «Данные» (`PhonePill` team-section.tsx:1156-1160, **без `onCall`** — звонок оттуда не пишется в `call_log`); `PhonePill` умеет `onCall` (phone-pill.tsx:20-29), обзвон передаёт (call-list-section.tsx:389).

**Поведение.** Владелец/админ видят в «Обзвоне» всю команду, тренер — свою сеть, инструктор — своих людей; показываются только подтверждённые `user_contacts`; нажатие пишет `call_log(started_at)`, затем результат да/позже/не взял/неверный; «неверный» (calllist.py:130-137) убирает номер, человека просят новый; статус «неверный» дня снимается, когда номера появляются (`clear_wrong`, contacts.py:156).

**План.** «Позвонить сразу»: кнопка основного номера в шапке карточки с `onCall` → `api.admin.callStart` (api.py:4110) и после возврата `callResult`; область видимости — как в «Команде». «Запросить замену номера»: новая таблица `contact_requests (id, user_id, requested_by, status pending/done/cancelled, created_at, decided_at, note)` по образцу `limit_requests` (db.py:1748-1764), уведомление по образцу `contacts_reminder`, защита 409 от повтора; кнопка в ContactsBlock (team-section.tsx:1131); статус «Запрошено / Ждёт номер / Готово» и история; у сотрудника — плашка в contacts-view.tsx. Новую таблицу добавить в `svc.delete_account` `_OWN_ROWS`.

**Вопросы.** Разрешать ли «Запросить замену», когда номера есть (сейчас «Попросить номер» даёт 409 `has_contacts`)? Кто отменяет заявку? Истекает ли она сама?

### Идея 14 — Повторные нарушения и рекомендации по штрафам

**Статус:** частично — история есть по двум категориям из четырёх; повторов и подсказок нет.

**Код.** Таблица `attendance_violations` (db.py:604-625): `UNIQUE(user_id, week_start_date)`, статус pending/penalized/waived, `kind` (`weekly` + `unmarked`, CHECK db.py:2125). Категории: `weekly` — «норма выходов» (violations.py:219-256, понедельник); `unmarked` — «не отметил график» (violations.py:268-284, 22:00). «Не сдал отчёт / неявка» — не строка нарушения: живёт в `shifts.report_state='no_show'` + `shortfall_*`, штраф через reports.py:391-426 (`finance.link_fine source='no_show'`). «Не выполнил объём» — нарушения нет вовсе. Штраф из нарушения: violations.py:342-373 `fine()` → `_penalize` → `finance.record_fine(source="attendance")`, штраф тренера → согласование (`finance.fine_status`); права `fine_direct`/`approve_fines`/`fine_request` permissions.py:67-70; UI violations-section.tsx:227-296. Предлагаемая сумма: violations.py:131-132 — `suggested_units = unmarked_fine_units` (по умолчанию 3) × личная `rate_base`. Подсчёта повторов нет нигде. Список: «Дисциплина», `GET /api/admin/violations`, `violations.listing` violations.py:143-159.

**План.** Без новой таблицы для подсчёта — запросы по `attendance_violations` + `shifts` (no_show) + `financial_transactions` (`source IN ('attendance','report','no_show')`, `kind='fine'`) дают повторы за любой период. `violations.history_summary(conn, user_id, kind, days)` рядом с `listing`, подсказка в `public()` и в форме штрата («N-е нарушение за 30 дней — рассмотрите увеличение»). Настройка окна/порога — ключ в `app_settings.SCHEMA` + `settings-groups.ts`. Решение остаётся за руководителем — `fine()` не меняется.

**Конфликты.** `UNIQUE(user_id, week_start_date)` мешает заводить строки неявок в `attendance_violations` — считать их агрегацией по `financial_transactions`. CHECK-ограничения `attendance_violations` (статус ↔ поля решения) — новые виды должны их уважать.

**Тесты.** `test_contacts.py` (12 тестов: цикл заявки, валидация, тренер решает только своих, отказ → повтор → прямая правка владельца, обзвон дня, результаты, история, неверный номер, «Попросить номер», «В график», область тренера, удаление аккаунта); `test_violations.py`; `test_norm_indicator.py`; `test_fines_exempt.py`.

---

## §6. Идея №5 — исследование Telegram Bot API (25.12, ZCode)

Источник — официальная страница https://core.telegram.org/bots/api, редакция «Bot API 10.5» от 22.11.2026; цитаты сверены по тексту страницы в день исследования.

### 5.1. Закрепление сообщений бота в личных чатах — можно

`pinChatMessage`: «Use this method to add a message to the list of pinned messages in a chat. In private chats and channel direct messages chats, all non-service messages can be pinned. Conversely, the bot must be an administrator with the 'can_pin_messages' right or the 'can_edit_messages' right to pin messages in groups and channels respectively.»

- В **личном чате** бот закрепляет любое несервисное сообщение этого чата без прав администратора; `unpinChatMessage` и `unpinAllChatMessages` — так же («In private chats and channel direct messages chats, all messages can be unpinned»).
- Ограничения: закрепить можно только сообщение **того же чата** (нельзя из чата A закрепить что-то в чате B); уведомление о закреплении в личных чатах **не приходит никогда** («Notifications are always disabled in channels and private chats»), параметр `disable_notification` ничего не меняет; список закрепов общий для чата — последнее закреплённое показывается в панели сверху, пользователь может открепить сам; бот узнаёт об этом только по обновлению `pinned_message` в сообщениях пользователя (если кто-то напишет).
- В **группах** нужно право `can_pin_messages`, в **каналах** — `can_edit_messages`.

Практический вывод для бота «Иди работай!»: технически можно закрепить в личке пользователя «меню-сообщение» (ссылка на Mini App, текущая неделя, норма) одним вызовом после `/start` или по команде, например `/zakrep`. Это дёшево и без риска. Что закрепление **не** даёт: это не напоминание — человек не получит ни звонка, ни баннера; закреплённое сообщение видно только пока он не открепит его и пока не закрепится что-то новое. Для «не забыл ли сотрудник про смену» годятся только существующие напоминания планировщика. Рекомендация: сделать команду `/zakrep` (закрепить карточку с кнопкой приложения и текущей неделей), автоматически — не закреплять: навязчиво, а эффекта на явку нет. В эту ночь команда не делалась — решение за владельцем.

### 5.2. Реакции пользователей на сообщения бота — можно, с оговорками

Обновление `Update.message_reaction` (тип `MessageReactionUpdated`): «Optional. A reaction to a message was changed by a user. The bot must be an administrator in the chat and must explicitly specify "message_reaction" in the list of allowed_updates to receive these updates. The update isn't received for reactions set by bots.»

`MessageReactionUpdated` содержит: `chat`, `message_id`, **`user`** («Optional. The user that changed the reaction, if the user isn't anonymous»), `actor_chat` (если реакцию поставил анонимный админ от имени чата), `date`, `old_reaction` (массив `ReactionType` — что было), `new_reaction` (что стало).

Типы реакций (`ReactionType`): `ReactionTypeEmoji` (обычный эмодзи), `ReactionTypeCustomEmoji` (премиум-эмодзи пакета), `ReactionTypePaid` (платная реакция — Telegram Stars).

Ограничения и условия:
1. Бот получает реакции **только на свои сообщения**; реакции, поставленные самим ботом, не приходят («The update isn't received for reactions set by bots»).
2. Нужно **явно подписаться**: `"message_reaction"` в `allowed_updates` (`deleteWebhook`/`setWebhook` или `getUpdates`); по умолчанию этот тип не приходит («…all update types except chat_member, message_reaction, and message_reaction_count (default)»). Наш бот запускает polling без `allowed_updates` — подписки сегодня нет.
3. «Бот должен быть администратором в чате»: в личном чате бот и так обладает всеми правами, условие выполняется само; в группе бота нужно назначить администратором.
4. Пользователь определяется **конкретно** (`user` с `id`), если он не анонимный админ группы — то есть по реакции можно понять, кто именно отреагировал, и сопоставить с `users.telegram_id`.
5. Для каналов и анонимных реакций есть отдельное агрегированное обновление `message_reaction_count` (`MessageReactionCountUpdated`: сколько раз реакция добавлена, без имени пользователя), приходит с задержкой «up to a few minutes».
6. Набор допустимых реакций задаёт чат (`available_reactions`); в личных чатах допустимы все эмодзи-реакции.

Практический вывод: реакции годятся как **лёгкая квитанция «прочитал / принял»** без нажатия кнопки: бот публикует, например, расписание на завтра или итог смены, сотрудник ставит 👍, и система фиксирует «увидел» с именем и временем — для отчёта «кто ознакомился». Это не надёжный канал для согласований: реакцию можно снять (`old_reaction`/`new_reaction` придут снова), поставить случайно, и она не заменяет явное «Принять» кнопкой. Рекомендация: при желании добавить подписку на `message_reaction` и журнал «реакций-квитанций» (кто, на какое сообщение, когда) с показом счётчика в рассылках; для дел с деньгами и сменами оставить кнопки. В эту ночь не делалось — решение за владельцем.

### 5.3. Итог

| Вопрос | Ответ | Что можно делать |
|---|---|---|
| Закреплять в личных чатах | Да, без прав администратора | Команда закрепления «меню»; без уведомлений — не замена напоминаниям |
| Реакции пользователей | Да, после подписки `message_reaction` | Квитанции «прочитал» с именем; в группах нужен админ-статус бота |
| Автоматический сбор статистики через аккаунт сотрудника (идея №10) | Не предмет Bot API: это userbot-клиенты (MTProto) от имени живого аккаунта | Не делалось: требует сессии чужого аккаунта на сервере, нарушает условия Telegram и небезопасно; сначала OCR |
