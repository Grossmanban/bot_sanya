"""12.12, ТЗ владельца «Доработка системы расчёта выплат и автоматических отчётов»: персональный отчёт после
фиксации выплаты — единый формат (заголовок по роли, период, расчёт, итог); сотруднику — личный результат,
тренеру и инструктору — командный по своим людям и личный, если работали сами; штрафы целыми штуками или
рублями; ставки и тарифные сетки — из настроек человека и его сети; до следующей ступени; памятка своего
тарифа; пустых блоков нет; свои штуки тренера не считаются дважды."""

import asyncio
from datetime import timedelta

from app import app_settings, finance, networks, payouts, rates
from app.notify import Notifier

from .conftest import requisites
from .test_api import key
from .test_payout_hotfix import intern, plain
from .test_payouts_manual import world
from .test_rates import WEEK, did_issued
from .test_tz2810_access import Recorder
from .test_violations import person

PERIOD = "12.10–18.10"
RULE = "━━━━━━━━━━━━━━"
# another period: the same person can't be paid twice for the same days
NEXT = [WEEK[0] + timedelta(days=8), WEEK[-1] + timedelta(days=8)]
LATER = [NEXT[0] + timedelta(days=8), NEXT[1] + timedelta(days=8)]
LADDER = [{"from": 1, "rate": 10}, {"from": 750, "rate": 20}, {"from": 1000, "rate": 30}]
MEMO = (
    "📌 ПАМЯТКА ПО СИСТЕМЕ ОПЛАТЫ\n\n"
    "Ставка зависит от общего оплачиваемого объёма команды за период выплаты:\n"
    "- До 750 шт. — 10 ₽/шт.\n- От 750 до 999 шт. — 20 ₽/шт.\n- От 1 000 шт. — 30 ₽/шт.\n\n"
    "Как работает система:\n\n"
    "При достижении нового порога соответствующая ставка применяется ко всему оплачиваемому объёму, "
    "а не только к единицам сверх порога.\n\n"
    "Важно:\n"
    "- Штрафы и вычеты команды не включаются в оплачиваемый объём.\n"
    "- При переходе на следующую ступень ставка пересчитывается для всего оплачиваемого объёма.\n"
    "- Тарифные пороги и ставки индивидуальны для каждого тренера и инструктора.")
TO_STEP = ("📈 ДО СЛЕДУЮЩЕЙ СТУПЕНИ\n\nТекущий результат: 740 шт.\nСледующий порог: 750 шт.\n\n"
           "Не хватило всего 10 шт. до перехода на ставку 20 ₽ за каждую единицу!")


def team_world(conn, make_user, ladder=LADDER, isteps=None):
    """Owner, the network «Север» (trainer Вера, employees Иван and Петя), two more employees, the ladders."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    extra = [person(conn, make_user, f"М{i}", network=north["id"]) for i in range(2)]
    requisites(conn, *extra)
    changes = {}
    if ladder:
        changes["ladder"] = ladder
        changes["ladder_period"] = "week"
    if isteps:
        changes["instructor_ladder"] = isteps
    networks.set_rates(conn, owner, north["id"], changes, key())
    return owner, north, vera, ivan, petya, extra


def instructor_world(conn, make_user, isteps):
    """The same network plus the instructor Ольга; Иван is her person."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user, isteps=isteps)
    olga = person(conn, make_user, "Ольга", network=north["id"], role="instructor")
    requisites(conn, olga)
    networks.set_instructor(conn, owner, ivan["id"], olga["id"], key())
    return owner, north, vera, ivan, petya, extra, olga


def pay(conn, owner, network, amounts, days=(WEEK[0], WEEK[-1]), **common):
    """`amounts` — [(person, rubles), …]: everyone of the list is in the payout."""
    return payouts.commit(conn, owner, "Зарплата", days[0], days[1], payouts.Rates.from_dict(common or None),
                          network["id"], [{"user_id": u["id"], "amount": a} for u, a in amounts], [], [], key())


def report(conn, batch, user):
    item = next(i for i in batch["items"] if i["user_id"] == user["id"])
    return plain(payouts.payout_paid_text(conn, item, PERIOD))


def fine(conn, owner, user, units):
    finance.create(conn, owner, user["id"], "fine", None, "Штраф", key(), units=units)


# ---------------------------------------------------------------- §1 the one format


def test_employee_report_as_in_the_order(conn, make_user):
    """ТЗ 1.1: обычный сотрудник — начислено, штраф целыми штуками, к выплате, расчёт, итог."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    fine(conn, owner, ivan, 20)
    batch = pay(conn, owner, north, [(ivan, 4200)])
    assert report(conn, batch, ivan) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Начислено: 35 шт.\nШтрафы: −20 шт.\nК выплате: 15 шт.\n\nРасчёт:\n15 шт. × 120 ₽ = 1 800 ₽\n\n"
        f"{RULE}\nИТОГО К ВЫПЛАТЕ: 1 800 ₽")


def test_employee_with_the_lazy_tax(conn, make_user):
    """ТЗ 1.2: разбивка по ставкам и что налог на лень стоит."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 5)  # ленивый день: копилка 5
    batch = pay(conn, owner, north, [(ivan, 4200)])  # 35 шт., из них 5 ленивых
    assert report(conn, batch, ivan) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\nС учётом налога на лень\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Начислено: 35 шт.\n\nРазбивка по ставкам:\n- 30 шт. × 120 ₽ = 3 600 ₽\n- 5 шт. × 100 ₽ = 500 ₽\n"
        "Налог на лень: 5 шт. оплачиваются по пониженной ставке 100 ₽ вместо 120 ₽.\n\n"
        f"{RULE}\nИТОГО К ВЫПЛАТЕ: 4 100 ₽")


def test_fines_and_deductions_in_pieces_or_in_rubles(conn, make_user):
    """Штраф и вычет, кратные ставке, — штуками («к выплате» — то, что уйдёт в зачёт тренеру); некратный вычет —
    рублями после расчёта; штраф целыми штуками поверх налога на лень тоже сходится до рубля."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    finance.create(conn, owner, ivan["id"], "deduction", 240, "Аванс", key())
    fine(conn, owner, ivan, 10)
    batch = pay(conn, owner, north, [(ivan, 4200), (vera, 0)])
    assert report(conn, batch, ivan) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Начислено: 35 шт.\nШтрафы: −10 шт.\nВычеты: −2 шт.\nК выплате: 23 шт.\n\n"
        "Расчёт:\n23 шт. × 120 ₽ = 2 760 ₽\n\n"
        f"{RULE}\nИТОГО К ВЫПЛАТЕ: 2 760 ₽")
    assert "- Выполнено: 35 шт.\n- Штрафы и вычеты: −12 шт.\n- Оплачиваемый объём: 23 шт." in report(conn, batch, vera)
    # вычет 150 ₽ не кратен ставке: в штуках его не показать
    finance.create(conn, owner, petya["id"], "deduction", 150, "Брак", key())
    batch = pay(conn, owner, north, [(petya, 4200), (vera, 0)], days=NEXT)
    assert report(conn, batch, petya) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Начислено: 35 шт.\n\nРасчёт:\n35 шт. × 120 ₽ = 4 200 ₽\nВычеты: −150 ₽\n\n"
        f"{RULE}\nИТОГО К ВЫПЛАТЕ: 4 050 ₽")
    assert "- Оплачиваемый объём: 33 шт." in report(conn, batch, vera)
    # штраф целыми штуками поверх налога на лень: оставшиеся штуки распадаются на ленивые и полные
    did_issued(conn, petya, LATER[0], 5)
    fine(conn, owner, petya, 5)
    batch = pay(conn, owner, north, [(petya, 30 * 120), (vera, 0)], days=LATER)
    assert report(conn, batch, petya) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\nС учётом налога на лень\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Начислено: 30 шт.\nШтрафы: −5 шт.\nК выплате: 25 шт.\n\nРазбивка по ставкам:\n"
        "- 20 шт. × 120 ₽ = 2 400 ₽\n- 5 шт. × 100 ₽ = 500 ₽\n"
        "Налог на лень: 5 шт. оплачиваются по пониженной ставке 100 ₽ вместо 120 ₽.\n\n"
        f"{RULE}\nИТОГО К ВЫПЛАТЕ: 2 900 ₽")


def test_the_total_is_the_sum_and_the_debt_stays_visible(conn, make_user):
    """ТЗ §7.7: итог — всё начисленное; что не смогло удержать — остаётся долгом и так и написано."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    finance.create(conn, owner, ivan["id"], "bonus", 300, "Премия", key())
    fine(conn, owner, ivan, 40)  # 4 800 ₽ — больше выплаты
    batch = pay(conn, owner, north, [(ivan, 4200)])  # 4 200 + 300 − 4 500 = 0, ещё 300 ₽ долга
    assert report(conn, batch, ivan).endswith(
        f"Штрафы: −4 500 ₽\nБонусы: +300 ₽\n\n{RULE}\nИТОГО К ВЫПЛАТЕ: 0 ₽\nОстаток долга на следующую выплату: 300 ₽")


# ---------------------------------------------------------------- §1.3, §4, §5, §6 the trainer


def test_trainer_team_report_next_step_and_memo(conn, make_user):
    """ТЗ 1.3, §5, §6: результат команды, расчёт, сколько не хватило до следующей ступени, памятка его сетки."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    fine(conn, owner, ivan, 51)
    batch = pay(conn, owner, north, [(vera, 0), (ivan, 791 * 120)])
    assert report(conn, batch, vera) == (
        "<b>📊 ОТЧЁТ ТРЕНЕРА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Результат команды:\n- Выполнено: 791 шт.\n- Штрафы: −51 шт.\n- Оплачиваемый объём: 740 шт.\n\n"
        "Расчёт командной выплаты:\n740 шт. × 10 ₽ = 7 400 ₽\n\n"
        f"{RULE}\nИТОГО К ВЫПЛАТЕ: 7 400 ₽\n\n{TO_STEP}\n\n{MEMO}")


def test_trainer_with_own_work_and_a_team(conn, make_user):
    """ТЗ §4: личный и командный результаты в одном сообщении, итог — сумма, после итога — два заработка."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    fine(conn, owner, vera, 5)
    fine(conn, owner, ivan, 51)
    batch = pay(conn, owner, north, [(vera, 4200), (ivan, 791 * 120)])
    assert report(conn, batch, vera) == (
        "<b>📊 ОТЧЁТ ТРЕНЕРА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
        "<b>👤 ЛИЧНЫЙ РЕЗУЛЬТАТ</b>\n\nВыполнено: 35 шт.\nШтрафы: −5 шт.\nК выплате: 30 шт.\n\n"
        "Расчёт:\n30 шт. × 120 ₽ = 3 600 ₽\n\n"
        "<b>👥 КОМАНДНЫЙ РЕЗУЛЬТАТ</b>\n\nВыполнено командой: 791 шт.\nШтрафы: −51 шт.\n"
        "Оплачиваемый объём: 740 шт.\n\nРасчёт:\n740 шт. × 10 ₽ = 7 400 ₽\n\n"
        f"{RULE}\nИТОГО К ВЫПЛАТЕ: 11 000 ₽\n\n"
        f"Личный заработок: 3 600 ₽\nКомандный заработок: 7 400 ₽\n\n{TO_STEP}\n\n{MEMO}")


def test_trainer_without_own_work_and_a_fine_is_paid_from_the_team(conn, make_user):
    """ТЗ §4: сам не работал — личного блока нет; его штраф удержан из командных и показан там же."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    fine(conn, owner, vera, 1)
    batch = pay(conn, owner, north, [(vera, 0), (ivan, 700 * 120)])
    text = report(conn, batch, vera)
    assert "ЛИЧНЫЙ РЕЗУЛЬТАТ" not in text and "Личный заработок" not in text
    assert ("- Выполнено: 700 шт.\n\nРасчёт командной выплаты:\n700 шт. × 10 ₽ = 7 000 ₽\n\nШтрафы: −120 ₽\n\n"
            f"{RULE}\nИТОГО К ВЫПЛАТЕ: 6 880 ₽") in text


def test_no_empty_blocks(conn, make_user):
    """ТЗ §2, §4, §7.12: без своей работы — нет личного блока, без команды — нет командного и памятки;
    сотруднику — только личный отчёт."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    batch = pay(conn, owner, north, [(vera, 2400)])  # сам работал, его люди не в выплате
    assert report(conn, batch, vera) == (
        "<b>📊 ОТЧЁТ ТРЕНЕРА</b>\n\n📅 Выплата за: 12.10–18.10\n\nВыполнено: 20 шт.\n\nРасчёт:\n"
        f"20 шт. × 120 ₽ = 2 400 ₽\n\n{RULE}\nИТОГО К ВЫПЛАТЕ: 2 400 ₽")
    batch = pay(conn, owner, north, [(ivan, 2400), (vera, 0)], days=NEXT)
    trainer = report(conn, batch, vera)
    assert trainer.startswith("<b>📊 ОТЧЁТ ТРЕНЕРА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
                              "Результат команды:\n- Выполнено: 20 шт.\n\n")
    assert "ЛИЧНЫЙ РЕЗУЛЬТАТ" not in trainer
    employee = report(conn, batch, ivan)
    assert employee == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\n\n📅 Выплата за: 12.10–18.10\n\nНачислено: 20 шт.\n\n"
        f"Расчёт:\n20 шт. × 120 ₽ = 2 400 ₽\n\n{RULE}\nИТОГО К ВЫПЛАТЕ: 2 400 ₽")


# ---------------------------------------------------------------- §2 instructors


def test_instructor_team_report_counts_their_people_by_their_ladder(conn, make_user):
    """ТЗ §2: инструктору — его люди по его сетке; люди тренера без инструктора в его объём не входят;
    предел после ставки тренера — в памятке."""
    owner, north, vera, ivan, petya, extra, olga = instructor_world(
        conn, make_user, [{"from": 1, "rate": 8}, {"from": 500, "rate": 15}, {"from": 900, "rate": 25}])
    batch = pay(conn, owner, north, [(olga, 0), (ivan, 400 * 120), (petya, 100 * 120), (vera, 0)])
    assert report(conn, batch, olga) == (
        "<b>📊 ОТЧЁТ ИНСТРУКТОРА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Результат ваших людей:\n- Выполнено: 400 шт.\n\n"
        "Расчёт командной выплаты:\n400 шт. × 8 ₽ = 3 200 ₽\n\n"
        f"{RULE}\nИТОГО К ВЫПЛАТЕ: 3 200 ₽\n\n"
        "📈 ДО СЛЕДУЮЩЕЙ СТУПЕНИ\n\nТекущий результат: 400 шт.\nСледующий порог: 500 шт.\n\n"
        "Не хватило всего 100 шт. до перехода на ставку 15 ₽ за каждую единицу!\n\n"
        "📌 ПАМЯТКА ПО СИСТЕМЕ ОПЛАТЫ\n\n"
        "Ставка зависит от общего оплачиваемого объёма ваших людей за период выплаты:\n"
        "- До 500 шт. — 8 ₽/шт.\n- От 500 до 899 шт. — 15 ₽/шт.\n"
        "- От 900 шт. — 20 ₽/шт. (в сетке 25 ₽ — сработал предел)\n\n"
        "Как работает система:\n\n"
        "При достижении нового порога соответствующая ставка применяется ко всему оплачиваемому объёму, "
        "а не только к единицам сверх порога.\n\n"
        "Важно:\n- Штрафы и вычеты ваших людей не включаются в оплачиваемый объём.\n"
        "- При переходе на следующую ступень ставка пересчитывается для всего оплачиваемого объёма.\n"
        "- Тарифные пороги и ставки индивидуальны для каждого тренера и инструктора.\n"
        "- Ставка инструктора не больше 20 ₽ за шт.: предел 150 ₽ минус ставка сотрудника и ставка тренера.")
    # тренеру — вся его команда (500 шт.) по его сетке
    trainer = report(conn, batch, vera)
    assert "- Выполнено: 500 шт.\n\nРасчёт командной выплаты:\n500 шт. × 10 ₽ = 5 000 ₽" in trainer
    assert "ваших людей" not in trainer


def test_instructor_with_own_work(conn, make_user):
    """ТЗ §4: у инструктора личное и командное в одном отчёте; на последней ступени «до следующей» нет."""
    owner, north, vera, ivan, petya, extra, olga = instructor_world(
        conn, make_user, [{"from": 1, "rate": 5}, {"from": 300, "rate": 12}])
    batch = pay(conn, owner, north, [(olga, 2400), (ivan, 300 * 120)])  # 20 своих, 300 — его человеком
    text = report(conn, batch, olga)
    assert text.startswith(
        "<b>📊 ОТЧЁТ ИНСТРУКТОРА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
        "<b>👤 ЛИЧНЫЙ РЕЗУЛЬТАТ</b>\n\nВыполнено: 20 шт.\n\nРасчёт:\n20 шт. × 120 ₽ = 2 400 ₽\n\n"
        "<b>👥 КОМАНДНЫЙ РЕЗУЛЬТАТ</b>\n\nВыполнено вашими людьми: 300 шт.\n\n"
        f"Расчёт:\n300 шт. × 12 ₽ = 3 600 ₽\n\n{RULE}\nИТОГО К ВЫПЛАТЕ: 6 000 ₽\n\n"
        "Личный заработок: 2 400 ₽\nКомандный заработок: 3 600 ₽")
    assert "ДО СЛЕДУЮЩЕЙ СТУПЕНИ" not in text
    assert "- До 300 шт. — 5 ₽/шт.\n- От 300 шт. — 12 ₽/шт." in text and "До 750 шт." not in text


# ---------------------------------------------------------------- §3 rates and ladders are the person's own


def test_rates_come_from_the_person_and_follow_the_settings(conn, make_user):
    """ТЗ §3.1: ставки — из личных настроек человека (150 и пониженная 130); поменялись — отчёт в новых."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    rates.set_user_rates(conn, owner, ivan["id"], {"personal_rate": 150}, key())
    did_issued(conn, ivan, WEEK[0], 5)
    batch = pay(conn, owner, north, [(ivan, 150 * 35)], rate_lazy=130)
    assert report(conn, batch, ivan) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\nС учётом налога на лень\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Начислено: 35 шт.\n\nРазбивка по ставкам:\n- 30 шт. × 150 ₽ = 4 500 ₽\n- 5 шт. × 130 ₽ = 650 ₽\n"
        "Налог на лень: 5 шт. оплачиваются по пониженной ставке 130 ₽ вместо 150 ₽.\n\n"
        f"{RULE}\nИТОГО К ВЫПЛАТЕ: 5 150 ₽")
    rates.set_user_rates(conn, owner, ivan["id"], {"personal_rate": 200}, key())
    batch = pay(conn, owner, north, [(ivan, 2000)], days=NEXT)  # копилка списана первой выплатой — без налога
    assert report(conn, batch, ivan) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\n\n📅 Выплата за: 12.10–18.10\n\nНачислено: 10 шт.\n\n"
        f"Расчёт:\n10 шт. × 200 ₽ = 2 000 ₽\n\n{RULE}\nИТОГО К ВЫПЛАТЕ: 2 000 ₽")


def test_each_leader_gets_the_memo_of_their_own_ladder(conn, make_user):
    """ТЗ §3.2, §6: у каждой сети своя сетка — и памятка у каждого тренера своя."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    south = networks.create(conn, owner, "Юг", key())
    sveta = person(conn, make_user, "Света", network=south["id"], role="trainer")
    kolya = person(conn, make_user, "Коля", network=south["id"])
    networks.set_trainer(conn, owner, south["id"], sveta["id"], key())
    networks.set_rates(conn, owner, south["id"], {
        "ladder": [{"from": 1, "rate": 8}, {"from": 500, "rate": 15}, {"from": 900, "rate": 25}],
        "ladder_period": "day"}, key())
    requisites(conn, sveta, kolya)
    first = pay(conn, owner, north, [(vera, 0), (ivan, 1200)])
    second = pay(conn, owner, south, [(sveta, 0), (kolya, 600 * 120)])
    vera_memo, sveta_memo = report(conn, first, vera), report(conn, second, sveta)
    assert "- До 750 шт. — 10 ₽/шт.\n- От 750 до 999 шт. — 20 ₽/шт.\n- От 1 000 шт. — 30 ₽/шт." in vera_memo
    assert "600 шт. × 15 ₽ = 9 000 ₽" in sveta_memo
    assert "- До 500 шт. — 8 ₽/шт.\n- От 500 до 899 шт. — 15 ₽/шт.\n- От 900 шт. — 25 ₽/шт." in sveta_memo
    assert "8 ₽/шт." not in vera_memo and "30 ₽/шт." not in sveta_memo
    assert "Не хватило всего 300 шт. до перехода на ставку 25 ₽ за каждую единицу!" in sveta_memo


def test_the_reached_step_pays_the_whole_volume_and_the_last_step_has_no_next(conn, make_user):
    """ТЗ §3.2, §5: достигнутая ступень оплачивает весь объём; на последней ступени «до следующей» нет."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    batch = pay(conn, owner, north, [(vera, 0), (ivan, 749 * 120)])
    text = report(conn, batch, vera)
    assert "749 шт. × 10 ₽ = 7 490 ₽" in text and "Не хватило всего 1 шт. до перехода на ставку 20 ₽" in text
    batch = pay(conn, owner, north, [(vera, 0), (ivan, 750 * 120)], days=NEXT)
    text = report(conn, batch, vera)
    assert "750 шт. × 20 ₽ = 15 000 ₽" in text and "ИТОГО К ВЫПЛАТЕ: 15 000 ₽" in text  # всё по 20, не 740 + 10
    assert "Не хватило всего 250 шт. до перехода на ставку 30 ₽ за каждую единицу!" in text
    batch = pay(conn, owner, north, [(vera, 0), (ivan, 1000 * 120)], days=LATER)
    text = report(conn, batch, vera)
    assert "1 000 шт. × 30 ₽ = 30 000 ₽" in text and "ДО СЛЕДУЮЩЕЙ СТУПЕНИ" not in text  # последняя ступень
    assert "ПАМЯТКА ПО СИСТЕМЕ ОПЛАТЫ" in text and "До 750 шт. — 10 ₽/шт." in text


def test_a_personal_commission_is_a_flat_rate(conn, make_user):
    """Личная ставка тренера заменяет его сетку: расчёт по ней, без «до следующей ступени», памятка — про ставку."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    rates.set_user_rates(conn, owner, vera["id"], {"personal_commission": 12}, key())
    batch = pay(conn, owner, north, [(vera, 0), (ivan, 1000 * 120)])  # сетка дала бы 30
    text = report(conn, batch, vera)
    assert "1 000 шт. × 12 ₽ = 12 000 ₽" in text and "ДО СЛЕДУЮЩЕЙ СТУПЕНИ" not in text
    assert ("Ставка с оплачиваемого объёма команды фиксированная: 12 ₽/шт. "
            "Личная ставка — ступени сети не применяются.") in text
    assert "До 750 шт." not in text


def test_the_cap_is_told_in_the_memo(conn, make_user):
    """Ступень выше предела (предел минус ставка сотрудника) оплачивается по пределу — памятка говорит об этом."""
    owner, north, vera, ivan, petya, extra = team_world(
        conn, make_user, ladder=[{"from": 1, "rate": 10}, {"from": 500, "rate": 45}])
    batch = pay(conn, owner, north, [(vera, 0), (ivan, 500 * 120)], piece_cap=140)  # предел 140 − 120 = 20
    text = report(conn, batch, vera)
    assert "500 шт. × 20 ₽ = 10 000 ₽" in text
    assert "- До 500 шт. — 10 ₽/шт.\n- От 500 шт. — 20 ₽/шт. (в сетке 45 ₽ — сработал предел)" in text
    assert "ДО СЛЕДУЮЩЕЙ СТУПЕНИ" not in text


# ---------------------------------------------------------------- §7 the team is counted once


def test_a_leaders_own_pieces_never_count_twice(conn, make_user):
    """ТЗ §7.13: свои штуки тренера не входят в объём команды, пока у сети не включено «считать тренера»."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    batch = pay(conn, owner, north, [(vera, 4200), (ivan, 1200)])
    text = report(conn, batch, vera)
    assert "Выполнено: 35 шт." in text and "Выполнено командой: 10 шт." in text
    assert "Командный заработок: 100 ₽" in text and "ИТОГО К ВЫПЛАТЕ: 4 300 ₽" in text
    networks.set_rates(conn, owner, north["id"], {"ladder_counts_trainer": True}, key())
    batch = pay(conn, owner, north, [(vera, 4200), (ivan, 1200)], days=NEXT)
    text = report(conn, batch, vera)
    assert "Выполнено командой: 45 шт." in text and "45 шт. × 10 ₽ = 450 ₽" in text


def test_trainee_pieces_go_to_the_internship_not_to_the_team(conn, make_user):
    """Штуки стажёра до цели стажировки не оплачиваются и в команду не идут — в отчёте тренера это отдельная строка."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    app_settings.update(conn, {"internship_units": 10})
    trainee, app = intern(conn, make_user, owner)
    conn.execute("UPDATE users SET network_id = ? WHERE id = ?", (north["id"], trainee["id"]))
    batch = pay(conn, owner, north, [(vera, 0), (ivan, 1200), (trainee, 1800)])  # стажёр: 15 шт., 10 — в стажировку
    text = report(conn, batch, vera)
    assert "- Выполнено: 25 шт.\n- В зачёт стажировки: −10 шт.\n- Оплачиваемый объём: 15 шт.\n\n" \
           "Расчёт командной выплаты:\n15 шт. × 10 ₽ = 150 ₽" in text


# ---------------------------------------------------------------- the template and the sending


def test_the_report_is_sent_after_the_payout_is_committed(conn, make_user):
    """После фиксации каждому уходит его отчёт одним сообщением; стажёру — ничего; расчёт — только в архив."""

    class Capture(Notifier):
        def __init__(self, conn):
            super().__init__(Recorder(), conn)
            self.archived = []

        async def send_document(self, chat_id, data, filename, caption=None):
            return True

        async def archive(self, tags, text, person=None, photo=None):
            self.archived.append((tags, text))
            return await super().archive(tags, text, person, photo)

    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    app_settings.update(conn, {"internship_units": 20})
    trainee, app = intern(conn, make_user, owner)
    conn.execute("UPDATE users SET network_id = ? WHERE id = ?", (north["id"], trainee["id"]))
    batch = pay(conn, owner, north, [(vera, 4200), (ivan, 791 * 120), (petya, 4800), (trainee, 1800)])
    n = Capture(conn)
    asyncio.run(n.payout_committed(batch, owner))
    reports = {chat: plain(t) for chat, t in n.bot.sent
               if "📅 Выплата за: 12.10–18.10" in t}
    assert set(reports) == {vera["telegram_id"], ivan["telegram_id"], petya["telegram_id"]}  # по одному, стажёру — нет
    assert reports[vera["telegram_id"]].startswith("<b>📊 ОТЧЁТ ТРЕНЕРА</b>")
    assert "Личный заработок: 4 200 ₽" in reports[vera["telegram_id"]]
    # стажёр сделал 15 шт., все — в стажировку: команде достались 791 + 40 штук, как и без него
    assert ("Выполнено командой: 846 шт.\nВ зачёт стажировки: −15 шт.\n"
            "Оплачиваемый объём: 831 шт.") in reports[vera["telegram_id"]]
    assert reports[ivan["telegram_id"]].startswith("<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>")
    assert all("РАСЧЁТ ВЫПЛАТЫ" not in t for _, t in n.bot.sent) and n.archived  # расчёт — в архив
    assert any(tags == ["выплата", "расчёт"] for tags, _ in n.archived)


def test_a_text_saved_before_the_new_placeholders_keeps_its_title_and_memo(conn, make_user):
    """Шаблон, сохранённый владельцем до этих подстановок (без {header} и {memo}), продолжает работать:
    заголовок стоит сверху, памятка — в конце."""
    owner, north, vera, ivan, petya, extra = team_world(conn, make_user)
    conn.execute("INSERT INTO message_texts (key, text, updated_at) VALUES ('payout_paid', ?, 't')",
                 ("Выплата за {period}\n{math}\nК выплате: {total}{debt}",))
    batch = pay(conn, owner, north, [(vera, 0), (ivan, 791 * 120)])
    text = report(conn, batch, vera)
    # 791 шт. — ступень «от 750»: все 791 по 20 ₽
    assert text.startswith("<b>📊 ОТЧЁТ ТРЕНЕРА</b>\n\nВыплата за 12.10–18.10\n"
                           "Результат команды:\n- Выполнено: 791 шт.\n\nРасчёт командной выплаты:\n"
                           "791 шт. × 20 ₽ = 15 820 ₽\nК выплате: 15 820 ₽")
    assert text.endswith("Не хватило всего 209 шт. до перехода на ставку 30 ₽ за каждую единицу!\n\n" + MEMO)
