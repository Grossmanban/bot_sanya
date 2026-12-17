"""09.12: единицы штрафов/вычетов и тренерская комиссия. Мастер: штуки в зачёт — сумма после вычета
долгов этой выплаты, округление вниз. Штраф в единицах за уже выплаченный день автоматически создаёт
тренеру/инструктору вычет по ставке той выплаты; без выплаты — нет вычета. Отмена/прощение гасит
связанный вычет, уже удержанный возвращает бонусом. Вычет в штуках после выплаты — тоже по ставке выплаты."""

from datetime import timedelta

from app import finance, networks, payouts
from app import services as svc

from .conftest import requisites
from .test_api import key
from .test_payouts_manual import rows_of, world
from .test_rates import WEEK, person

LADDER = [{"from": 1, "rate": 10}, {"from": 8, "rate": 25}]


def paid_week(conn, owner, north, vera, ivan, extra=()):
    """Выплата за неделю: Иван 1200 ₽ (10 шт), Вера — командные; ступени 10/25 → ставка выплаты 25."""
    networks.set_rates(conn, owner, north["id"], {"ladder": LADDER}, key())
    choices = [{"user_id": vera["id"], "amount": 0}, {"user_id": ivan["id"], "amount": 1200}]
    choices += [{"user_id": u["id"], "amount": 0} for u in extra]
    return payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                          choices, [], [], key())


def linked(conn, tx_id):
    return [dict(r) for r in conn.execute("SELECT * FROM financial_transactions WHERE linked_tx_id = ?", (tx_id,))]


def test_units_are_net_of_debts_and_floor(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    finance.create(conn, owner, ivan["id"], "deduction", 300, "Брак", key())
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200}, {ivan["id"], vera["id"]})
    assert rows[ivan["id"]]["entered_units"] == 10  # штуки из суммы — целые, вниз
    assert rows[vera["id"]]["team_volume"] == 7  # в зачёт тренеру — после вычета долга: 10 − 3
    rows = rows_of(conn, WEEK[0], WEEK[-1], {petya["id"]: 1250}, {petya["id"]})
    assert rows[petya["id"]]["entered_units"] == 10  # 1250 // 120 — дробные штуки вниз
    finance.create(conn, owner, petya["id"], "fine", None, "Прогул", key(), units=2)  # 240 ₽
    rows = rows_of(conn, WEEK[0], WEEK[-1], {petya["id"]: 1200}, {petya["id"], vera["id"]})
    assert rows[petya["id"]]["entered_units"] == 10 and rows[vera["id"]]["team_volume"] == 8  # 10 − 2 в зачёт


def test_fine_after_payout_claws_back_at_the_paid_rate(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    paid_week(conn, owner, north, vera, ivan)
    fine = finance.create(conn, owner, ivan["id"], "fine", None, "Прогул", key(), event_date=WEEK[0], units=2).tx
    claw = linked(conn, fine["id"])
    assert len(claw) == 1 and claw[0]["user_id"] == vera["id"]
    assert claw[0]["type"] == "deduction" and claw[0]["amount"] == 50  # 2 шт × 25 — ставка выплаты
    assert claw[0]["pieces"] == 2 and claw[0]["rate"] == 25 and claw[0]["status"] == "active"


def test_fine_without_a_payout_has_no_clawback(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    fine = finance.create(conn, owner, ivan["id"], "fine", None, "Прогул", key(), event_date=WEEK[0], units=2).tx
    assert linked(conn, fine["id"]) == []


def test_ruble_fine_without_units_has_no_clawback(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    paid_week(conn, owner, north, vera, ivan)
    tx = finance.record(conn, user_id=ivan["id"], type="fine", amount=300, reason="Без единиц",
                        actor_tg=999, event_date=WEEK[0].isoformat())
    assert linked(conn, tx["id"]) == []


def test_instructor_loses_his_share_too(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    igor = person(conn, make_user, "Игорь", network=north["id"], role="instructor")
    networks.set_instructor(conn, owner, ivan["id"], igor["id"], key())
    requisites(conn, igor)
    paid_week(conn, owner, north, vera, ivan, extra=(igor,))
    fine = finance.create(conn, owner, ivan["id"], "fine", None, "Прогул", key(), event_date=WEEK[0], units=2).tx
    claw = {c["user_id"]: c for c in linked(conn, fine["id"])}
    assert claw[vera["id"]]["amount"] == 50  # 2 × 25
    assert claw[igor["id"]]["amount"] == 10  # 2 × 5 (дельта 30 − тренер 25)


def test_trainers_fine_claws_back_on_approval(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    paid_week(conn, owner, north, vera, ivan)
    tx = finance.create(conn, vera, ivan["id"], "fine", None, "Прогул", key(), event_date=WEEK[0], units=2).tx
    assert tx["status"] == "pending_admin_approval" and linked(conn, tx["id"]) == []
    finance.decide(conn, owner, tx["id"], True, None, key())
    assert len(linked(conn, tx["id"])) == 1


def test_cancel_and_forgive_release_the_clawback(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    paid_week(conn, owner, north, vera, ivan)
    fine = finance.create(conn, owner, ivan["id"], "fine", None, "Прогул", key(), event_date=WEEK[0], units=2).tx
    finance.cancel(conn, owner, fine["id"], "Ошибка", key())
    assert linked(conn, fine["id"])[0]["status"] == "cancelled"

    fine2 = finance.create(conn, owner, ivan["id"], "fine", None, "Ещё", key(), event_date=WEEK[1], units=2).tx
    # следующая выплата удерживает вычет тренера (другая неделя — без пересечения)
    week2 = WEEK[-1] + timedelta(days=1)
    payouts.commit(conn, owner, "Зарплата 2", week2, week2, payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": vera["id"], "amount": 120}], [], [], key())
    assert finance.get(conn, linked(conn, fine2["id"])[0]["id"])["status"] == "offset"
    finance.forgive(conn, owner, fine2["id"], None, key())
    bonus = [t for t in linked(conn, fine2["id"]) if t["type"] == "bonus"]
    assert bonus and bonus[0]["user_id"] == vera["id"] and bonus[0]["amount"] == 50


def test_owners_rule_fines_cut_the_units_and_move_the_ladder(conn, make_user):
    """12.12 (правило владельца, его примеры): 1200 ₽ по ставке 120 — 10 шт.; штраф 5 шт. — тренеру в зачёт 5 шт.
    по ставке ступени; 750 шт. со ступенью 20 ₽ минус штраф 5 шт. — 745 шт. по 10 ₽: лестница смотрит на объём
    после штрафов и вычетов."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    networks.set_rates(conn, owner, north["id"],
                       {"ladder": [{"from": 1, "rate": 10}, {"from": 750, "rate": 20}]}, key())
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200, petya["id"]: 90_000}, {ivan["id"], petya["id"], vera["id"]})
    assert rows[ivan["id"]]["entered_units"] == 10  # 1200 ÷ 120
    assert rows[vera["id"]]["team_volume"] == 760 and rows[vera["id"]]["commission"] == 760 * 20  # 750 шт. → 20 ₽
    finance.create(conn, owner, petya["id"], "fine", None, "Прогул", key(), units=5)  # 600 ₽
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200, petya["id"]: 90_000}, {ivan["id"], petya["id"], vera["id"]})
    assert rows[petya["id"]]["entered_units"] == 750 and rows[petya["id"]]["fines"] == 600
    assert rows[vera["id"]]["team_volume"] == 755 and rows[vera["id"]]["commission"] == 755 * 20  # 745 + 10
    rows = rows_of(conn, WEEK[0], WEEK[-1], {petya["id"]: 90_000}, {petya["id"], vera["id"]})
    assert rows[vera["id"]]["team_volume"] == 745  # 750 − 5
    assert rows[vera["id"]]["commission_detail"]["step_rate"] == 10 and rows[vera["id"]]["commission"] == 7450
    finance.create(conn, owner, ivan["id"], "fine", None, "Опоздание", key(), units=5)  # 600 ₽
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200}, {ivan["id"], vera["id"]})
    assert rows[ivan["id"]]["fines"] == 600 and rows[vera["id"]]["team_volume"] == 5
    assert rows[vera["id"]]["commission"] == 50  # 5 шт. × 10 ₽


def test_piece_deduction_after_payout_uses_the_paid_rate(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    paid_week(conn, owner, north, vera, ivan)
    out = finance.piece_deduction(conn, owner, ivan["id"], WEEK[0], 3, "Брак", key())
    trainer_tx = next(t for t in out if t["user_id"] == vera["id"])
    assert trainer_tx["amount"] == 75 and trainer_tx["rate"] == 25  # ставка выплаты, не дня (10)
