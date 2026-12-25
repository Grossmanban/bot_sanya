"""Who may do what. One place for the role rules so the API, the bot and the UI agree.

Roles (agreed with the owner, ТЗ v9.1 + one extra):
  owner    — Super Admin: ADMIN_IDS from config, there may be several. Everything, incl. money
             (deductions, payouts), blocking accounts, roles, the day's global output.
  admin    — works with everyone: schedule, reports, fines without approval, bonuses, pauses,
             broadcasts. No money operations, no blocking, no roles.
  trainer  — like an admin but only for people of their own network; fines go to an owner for approval.
  instructor — (ТЗ 27.10 §22–23) works under the network's trainer with the people assigned to them only:
             schedule, reports, discipline; fines go for approval. The role alone opens nobody else.
  employee — their own schedule, reports and balance.
"""

from .config import settings

OWNER, ADMIN, TRAINER, INSTRUCTOR, EMPLOYEE = "owner", "admin", "trainer", "instructor", "employee"
ROLE_TITLES = {OWNER: "Владелец", ADMIN: "Администратор", TRAINER: "Тренер", INSTRUCTOR: "Инструктор", EMPLOYEE: "Сотрудник"}


def is_owner(user: dict | None) -> bool:
    return bool(user) and user["telegram_id"] in settings.admin_ids


def role_of(user: dict | None) -> str:
    if not user:
        return EMPLOYEE
    if is_owner(user):
        return OWNER
    return user["role"] if user["role"] in (ADMIN, TRAINER, INSTRUCTOR) else EMPLOYEE


def is_staff(user: dict | None) -> bool:
    """Has the admin panel at all (scope may still be limited for trainers)."""
    if not user or user["status"] != "approved" or user["account_state"] == "blocked":
        return False
    # any personal grant from «Команда» opens the panel too, even for a plain employee (30.11)
    return role_of(user) in (OWNER, ADMIN, TRAINER, INSTRUCTOR) or bool(user.get("grants"))


def sees_everyone(user: dict | None) -> bool:
    return role_of(user) in (OWNER, ADMIN)


def manages(actor: dict | None, target: dict | None) -> bool:
    """Actor may act on target's schedule/reports/discipline."""
    if not actor or not target or not is_staff(actor):
        return False
    if sees_everyone(actor):
        return True
    if role_of(actor) == INSTRUCTOR:  # only the people assigned to them
        return target.get("instructor_id") == actor["id"] and target["id"] != actor["id"]
    if role_of(actor) != TRAINER:  # an employee with a personal grant (18.11) manages nobody
        return False
    # a trainer — the network they lead (networks.trainer_id, ТЗ 28.10 В32); set_role/set_member keep a trainer the head
    # of their own network, so the fallback to network_id only covers rows read without led_network_id
    led = actor.get("led_network_id") or actor.get("network_id")
    return led is not None and led == target.get("network_id") and target["id"] != actor["id"]


# capability -> roles that have it (trainers additionally need manages(actor, target))
CAN = {
    "money": {OWNER},               # deductions, payouts, paying off debts in bulk
    "block": {OWNER},
    "roles": {OWNER},
    "global_actual": {OWNER},
    "networks": {OWNER},
    "fine_direct": {OWNER, ADMIN},  # trainers' fines wait for an owner or an admin
    "approve_fines": {OWNER, ADMIN},
    "forgive_fines": {OWNER, ADMIN, TRAINER, INSTRUCTOR},  # «Простить» a fine, the reason is optional; a trainer — their network
    "fine_request": {TRAINER, INSTRUCTOR},
    "bonus": {OWNER, ADMIN, TRAINER},
    "pause": {OWNER, ADMIN, TRAINER, INSTRUCTOR},
    "work_status": {OWNER, ADMIN, TRAINER, INSTRUCTOR},  # 18.11: «Работаю» переключают только начальники — manages(actor, target)
    "review": {OWNER, ADMIN, TRAINER, INSTRUCTOR},
    # 25.12 (ТЗ «Пешеходы» №10): «Замеры» — скриншоты промежуточных результатов; владелец и админ — по роли,
    # тренер/инструктор — свои люди (срез даёт perms.can(actor, "work_checks", target) через manages), а
    # сотруднику право открывается личным тумблером «Замеры работы»
    "work_checks": {OWNER, ADMIN, TRAINER, INSTRUCTOR},
    "analytics": {OWNER, ADMIN, TRAINER, INSTRUCTOR},  # 09.12: показатели сотрудников; тренер/инструктор — своя сеть
    "schedule": {OWNER, ADMIN, TRAINER, INSTRUCTOR},
    "broadcast_all": {OWNER, ADMIN},
    "broadcast_network": {OWNER, ADMIN, TRAINER, INSTRUCTOR},  # an instructor — only the people assigned to them
    "settings": {OWNER, ADMIN},
    "points": {OWNER, ADMIN},
    "registrations": {OWNER, ADMIN},
    # 18.12 (ТЗ онбординга §16; the owner's decision of 18.12, question 4): the rights of onboarding as personal
    # toggles. By role the owner and the administrator have them all through «Онбординг»; a trainer or an instructor
    # gets one only when it is granted. They divide the section: to look, to assign the training by hand, to send the
    # waves of invitations, to confirm the training and the exit into the team
    "candidates_view": {OWNER, ADMIN},   # the lists, the questionnaires, the history and the load — no actions
    "training_assign": {OWNER, ADMIN},   # the trainer, the date, the time and the place by hand; the list of a date
    "training_waves": {OWNER, ADMIN},    # the waves of invitations on a date and the final choice
    "training_confirm": {OWNER, ADMIN},  # the trainers' requests, the access to the app, the acceptance into the team
    # 25.12 (ТЗ «Пешеходы» №17): начинать обучение своего кандидата сразу, без запроса владельцу и администратору.
    # Отменяет только согласование начала — остальные действия онбординга правом не открываются. Тренеру выдаётся
    # личным тумблером; владельцу и администратору есть по роли
    "training_autostart": {OWNER, ADMIN},
    "profiles": {OWNER, ADMIN},
    "contacts": {OWNER, ADMIN, TRAINER, INSTRUCTOR},  # 10.12: contacts for calls — confirm the numbers; a trainer/instructor — their people
    "manuals": {OWNER, ADMIN},      # ТЗ 28.10 §12: create, upload, edit, give and take back manuals     # ТЗ 28.10 §7: approve, reject and edit employees' profiles (payment details — money)
    "remind_profiles": {OWNER, ADMIN, TRAINER, INSTRUCTOR},  # «📢 Напомнить о заполнении»: a trainer — their people
    "export": {OWNER, ADMIN, TRAINER, INSTRUCTOR},
    "raspred": {OWNER, ADMIN, TRAINER, INSTRUCTOR},  # the list for the work chat; a trainer gets their network's
    "assign_points": {OWNER, ADMIN, TRAINER, INSTRUCTOR},  # 19.11: «Распределение по точкам»; a trainer — their
    # network's people, an instructor — their people (assign.may_assign checks the target; the target's role
    # doesn't matter, 01.12); the personal grant of the same name lets any employee distribute anyone
    "all_people": {OWNER, ADMIN},   # works with the whole team, not one network (company-wide goals, events)
    "invites": {OWNER},             # ТЗ 27.10 §6, §8: owner invitations, «Обновить все ссылки»
    "access_log": {OWNER, ADMIN},   # ТЗ 27.10 §5: «Попытки доступа»
    "groups": {OWNER, ADMIN},       # ТЗ 27.10 §26–27: «Предзакреп» / «Основная команда»
    "products": {OWNER, ADMIN},     # ТЗ 27.10 §28: give and take access to «Работа» products
    "alice": {OWNER, ADMIN},        # ТЗ 27.10 §32, §38: QR codes, search queries, moderation, statistics
    "grants": {OWNER, ADMIN},       # 18.11: the personal toggles in «Команда» (broadcasts to everyone, onboarding)
    "delete_accounts": {OWNER},     # 01.12: full account deletion with all data — irreversible; 18.12 (ТЗ онбординга
    # §14, §16): только владелец — правом не выдаётся (исключено из GRANTABLE и GRANT_CATALOG), выданное раньше
    # снимает миграция 86 и игнорируется всегда, даже если строка вставлена прямо в user_grants в обход API
    # 01.12 LADDER (docs/tz-ladder.md): career statuses, LP, achievements
    "ladder": {OWNER, ADMIN},       # overview, recommendations, status decisions, exceptions, full history
    "lp": {OWNER, ADMIN, TRAINER},  # LP operations and history within manages (a trainer — their network)
    "achievements": {OWNER},        # the achievements catalog and reward templates — owner only
    "achievement_confirm": {OWNER, ADMIN, TRAINER},  # confirm an achievement claim (a trainer — manages)
    "duels": {OWNER, ADMIN, TRAINER, INSTRUCTOR},  # 10.12: «Дуэль» for their own people (a trainer — their network, an
    # instructor — their people); an employee — by the personal toggle «Дуэли — может устраивать». The grant alone
    # doesn't widen the circle: for that there is duels_all
    "duels_all": {OWNER, ADMIN},       # 10.12: duels between any two people of the team, not only one's own
    "finance": {OWNER},                # 11.12 (ТЗ финансовой системы): «Финансы владельца» — только владелец,
    # грантом не выдаётся никому (исключено из GRANTABLE и GRANT_CATALOG)
    "subscription_delivery": {OWNER, ADMIN},  # 11.12 (фонд, этап 4): подтверждать выдачу услуги по подписке —
    # очередь без цен и процентов; выдаётся личным тумблером, как все гранты действует на всю команду
}

# 30.11: personal grants live in user_grants (a list of capabilities in user["grants"]). Everything except
# roles/grants can be granted from «Команда» — those two would let the holder promote themselves.
# lp_manage (LADDER) is grantable but lives outside CAN: it opens LP operations on anyone, never history/profiles.
# The LADDER management rights (ladder/lp/achievements/achievement_confirm) stay role-bound — not grantable.
GRANTABLE = (frozenset(CAN) | {"lp_manage"}) - {"roles", "grants", "ladder", "lp", "achievements", "achievement_confirm",
                                                "finance", "delete_accounts"}

# these grants only the owner may give or take (LADDER «Управление LP», docs/tz-ladder.md §8.4)
OWNER_ONLY_GRANTS = {"lp_manage"}

# a granted capability may open related ones: «Рассылка всем» also opens the «Рассылка» section itself; the toggle
# «Дуэли — вся команда» without the right to arrange them would promise what the person can't do (10.12).
# 18.12: «Онбординг» is all four of its rights, and each of the three acting ones opens the view of the candidates —
# there is nothing to assign, to send or to confirm without the lists
GRANT_IMPLIES = {
    "broadcast_all": ("broadcast_network",),
    "duels_all": ("duels",),
    "registrations": ("candidates_view", "training_assign", "training_waves", "training_confirm", "training_autostart"),
    "training_assign": ("candidates_view",),
    "training_waves": ("candidates_view",),
    # 25.12: who may approve a start may start their own candidate without asking — the request only added a step
    "training_confirm": ("candidates_view", "training_autostart"),
    # 25.12 (ТЗ «Пешеходы» №10): кто смотрит отчёты, тот и замеряет
    "review": ("work_checks",),
}

# the granting UI reads this catalog (GET /api/admin/grants-catalog): Russian title, hint, group
GRANT_GROUPS = ("Финансы", "Смены и график", "Люди", "Связь", "Настройки и материалы")
GRANT_CATALOG = {
    "money": ("Выплаты и деньги", "Мастер выплат, вычеты, личные ставки и налог на лень — по всей команде", "Финансы"),
    "fine_direct": ("Штрафы без согласования", "Назначать и отменять штрафы любому сотруднику сразу", "Финансы"),
    "fine_request": ("Штрафы на согласование", "Предлагать штрафы — их утверждает владелец или администратор", "Финансы"),
    "approve_fines": ("Согласование штрафов", "Утверждать или отклонять предложенные штрафы", "Финансы"),
    "forgive_fines": ("Прощение штрафов", "Прощать штрафы любому сотруднику", "Финансы"),
    "bonus": ("Бонусы", "Начислять бонусы любому сотруднику", "Финансы"),
    "lp_manage": ("Управление LP", "Начислять и списывать LP любому сотруднику; чужие профили и история LP не открываются, аннулирование — только своих операций", "Финансы"),
    "schedule": ("График смен", "Править и удалять смены любого сотрудника", "Смены и график"),
    "raspred": ("Распред", "Списки смен для рабочего чата по всей команде", "Смены и график"),
    "assign_points": ("Распределение по точкам", "Ставить любого сотрудника на любую точку, вне сети", "Смены и график"),
    "review": ("Отчёты и журнал", "Отчёты, дисциплина и журнал финансов по всей команде", "Смены и график"),
    "work_checks": ("Замеры работы", "Загружать скриншоты промежуточных результатов, подтверждать распознавание и вести историю замеров своих людей", "Смены и график"),
    "analytics": ("Аналитика", "Показатели сотрудников: объёмы, штрафы, производительность и качество", "Смены и график"),
    "work_status": ("Статус работы", "Переключать «Работаю / Не работаю» любому сотруднику", "Смены и график"),
    "pause": ("Пауза", "Ставить и снимать паузу любому сотруднику", "Смены и график"),
    "global_actual": ("Факт дня", "Глобальный факт дня и массовое аннулирование штрафов за день", "Смены и график"),
    "export": ("Выгрузка", "Экспорт таблицы смен по всей команде", "Смены и график"),
    "registrations": ("Онбординг", "Анкеты, обучение и приём в команду — без согласования с админом; включает все четыре права онбординга", "Люди"),
    # 18.12 (ТЗ онбординга §16): the rights of onboarding one by one — for those who lead only a part of it
    "candidates_view": ("Кандидаты — просмотр", "Список кандидатов, анкеты, история кандидата, приглашения и нагрузка обучающих — без действий", "Люди"),
    "training_assign": ("Назначение обучения", "Назначать обучающего, дату, время и место, вести список обучающих на дату, отменять обучение; кандидаты — просмотр", "Люди"),
    "training_waves": ("Массовые приглашения", "Волны приглашений на дату и окончательный выбор; кандидаты — просмотр", "Люди"),
    "training_confirm": ("Подтверждение обучения и выхода", "Запросы обучающих, доступ к приложению и приём в команду; кандидаты — просмотр", "Люди"),
    "training_autostart": ("Начинать обучение без согласования", "Начать обучение и стажировку своего кандидата сразу, без запроса владельцу и администратору; остальные действия онбординга не открывает", "Люди"),
    "profiles": ("Профили", "Правка данных сотрудников и решение заявок на изменения", "Люди"),
    "contacts": ("Контакты для связи", "Подтверждать и править номера телефонов сотрудников после звонка", "Люди"),
    "remind_profiles": ("Напоминания о профиле", "«Напомнить о заполнении» по всей команде", "Люди"),
    "block": ("Блокировка", "Блокировать и разблокировать сотрудников, скрывать из команды", "Люди"),
    "networks": ("Сети", "Создание и правка сетей, привязка тренеров и инструкторов", "Люди"),
    "all_people": ("События и цели — вся команда", "Общекомандные события и цели, не только своей сети", "Люди"),
    "duels": ("Дуэли — может устраивать", "Устраивать дуэли для своих людей: вызов, приём заявок, ставка", "Люди"),
    "duels_all": ("Дуэли — вся команда", "Устраивать дуэли между любыми сотрудниками, не только своими людьми", "Люди"),
    "invites": ("Приглашения", "Инвайты, QR-коды и обновление ссылок доступа", "Люди"),
    "access_log": ("Попытки доступа", "Журнал попыток входа и восстановление доступа", "Люди"),
    "groups": ("Группы Telegram", "«Предзакреп» / «Основная команда»: режимы и состав", "Люди"),
    "products": ("Продукты «Работа»", "Выдача и отзыв доступа к продуктам сотрудникам", "Люди"),
    "subscription_delivery": ("Выдача подписок", "Подтверждать выдачу услуги по подписке сотруднику — без цен и процентов", "Люди"),
    "broadcast_all": ("Рассылка всем", "Рассылки всей команде; включает и право «Рассылка»", "Связь"),
    "broadcast_network": ("Рассылка", "Раздел «Рассылка»; личный грант действует на всю команду", "Связь"),
    "alice": ("Алиса и Плюс", "Модерация выполнений, QR-коды и статистика продуктов «Работа»", "Связь"),
    "settings": ("Настройки", "Настройки приложения, шаблоны текстов и причин", "Настройки и материалы"),
    "points": ("Точки", "Создание и правка точек, надбавки за точку", "Настройки и материалы"),
    "manuals": ("Методички", "Создание, выдача и отзыв методичек", "Настройки и материалы"),
}

# granting these asks for a confirmation in the UI — real money, disabling people, mass annulment
DANGEROUS_GRANTS = {"money", "block", "global_actual"}


def has_grant(user: dict | None, capability: str) -> bool:
    if not user:
        return False
    grants = user.get("grants") or ()
    return capability in grants or any(capability in GRANT_IMPLIES.get(g, ()) for g in grants)


def can(actor: dict | None, capability: str, target: dict | None = None) -> bool:
    if not actor or not is_staff(actor):
        return False
    # 11.12: finance — только владелец по построению; грант finance игнорируется всегда,
    # даже если строка вставлена прямо в user_grants в обход API. 18.12 (ТЗ онбординга §14): delete_accounts — то же
    if capability not in ("finance", "delete_accounts") and has_grant(actor, capability):
        return True  # a personal grant acts on the whole team, like an admin's (30.11)
    if role_of(actor) not in CAN[capability]:
        return False
    return target is None or manages(actor, target)


def capabilities(user: dict) -> list[str]:
    return sorted(c for c in CAN if can(user, c))
