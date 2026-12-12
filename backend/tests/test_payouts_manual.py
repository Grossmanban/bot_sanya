"""18.11: ручные суммы в мастере выплат — штуки из ставки, комиссии с включённых, полный зачёт денег,
сброс копилок и список для банка. 19.11: ручная сумма не режется ничем «по фактическим» — долг
списывается с полной введённой суммы, копилка налога на лень на выплату не влияет."""

from datetime import date, timedelta

import pytest

from app import finance, networks, payouts
from app import permissions as perms
from app import services as svc
from app.api import create_app
from app.notify import Notifier
from app.timeutil import now_local

from .conftest import requisites
from .test_api import headers, key
from .test_rates import WEEK, did, did_issued, person  # noqa: F401 — person re-exported for the fixtures below
from .test_tz2810_access import Recorder

FUTURE = WEEK[-1] + timedelta(days=30)


def world(conn, make_user):
    """Owner, the network «Север»: trainer Вера, employees Иван и Петя (both with requisites)."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    north = networks.create(conn, owner, "Север", svc.new_key())
    vera = person(conn, make_user, "Вера", network=north["id"], role="trainer")
    ivan = person(conn, make_user, "Иван", network=north["id"])
    petya = person(conn, make_user, "Петя", network=north["id"])
    networks.set_trainer(conn, owner, north["id"], vera["id"], svc.new_key())
    requisites(conn, vera, ivan, petya)
    return owner, north, vera, ivan, petya


def rows_of(conn, d_from, d_to, amounts, included, **common):
    return {r["user_id"]: r for r in payouts.calculate(conn, d_from, d_to, payouts.Rates.from_dict(common or None),
                                                       None, amounts, included)}


# ---------------------------------------------------------------- sums → units → commissions


def test_units_feed_the_trainer_and_the_lazy_tax_applies(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 10)  # a lazy day (below 20): 10 pieces into the pool
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200}, {ivan["id"], vera["id"]})
    # 1200 ₽ at the common 120 → 10 units; 09.12: the pool taxes them first — all 10 at the lazy 100
    assert rows[ivan["id"]]["entered_amount"] == 1200 and rows[ivan["id"]]["entered_units"] == 10
    assert rows[ivan["id"]]["pieces_pay"] == 1000 and rows[ivan["id"]]["lazy_units"] == 10
    assert rows[ivan["id"]]["auto_pay"] == 10 * 100
    assert rows[ivan["id"]]["plan_volume"] == 20  # the plan of the day (did() defaults to 20)
    # the trainer's commission: 10 units × min(trainer_commission=10, delta=30) — she did nothing herself
    vera_row = rows[vera["id"]]
    assert vera_row["team_volume"] == 10 and vera_row["commission"] == 100
    assert vera_row["commission_detail"] == {"volume": 10, "step_rate": 10, "rate": 10, "amount": 100}
    # a personal rate changes the units: 1200 ₽ at 200 → 6 units, all lazy → 600
    from app import rates

    rates.set_user_rates(conn, owner, ivan["id"], {"personal_rate": 200}, svc.new_key())
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200}, {ivan["id"], vera["id"]})
    assert rows[ivan["id"]]["entered_units"] == 6 and rows[vera["id"]]["team_volume"] == 6
    assert rows[ivan["id"]]["pieces_pay"] == 600


def test_commissions_count_only_the_included_people(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200, petya["id"]: 2400}, {ivan["id"], vera["id"]})
    # Пётр unticked: his 20 units never reach the trainer
    assert rows[vera["id"]]["team_volume"] == 10 and rows[vera["id"]]["commission"] == 100
    both = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200, petya["id"]: 2400}, {ivan["id"], petya["id"], vera["id"]})
    assert both[vera["id"]]["team_volume"] == 30 and both[vera["id"]]["commission"] == 300


def test_a_trainer_with_zero_of_his_own_lives_on_the_team(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    # her amount 0 — the team's money still pays her; the wizard allows the sum 0 for a trainer
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": vera["id"], "amount": 0}, {"user_id": ivan["id"], "amount": 1200}], [], [],
                           svc.new_key())
    item = next(i for i in batch["items"] if i["user_id"] == vera["id"])
    assert item["entered_amount"] == 0 and item["entered_units"] == 0
    assert item["commission"] == 100 and item["total"] == 100
    assert next(i for i in batch["items"] if i["user_id"] == ivan["id"])["total"] == 1200


def test_a_ticked_person_without_a_sum_is_refused(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    with pytest.raises(svc.ServiceError) as e:
        payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                       [{"user_id": petya["id"], "amount": None}], [], [], svc.new_key())
    assert e.value.code == "amount_required" and "Петя" in e.value.message


# ---------------------------------------------------------------- the full settling


def test_every_open_money_settles_regardless_of_date(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    bonus = finance.create(conn, owner, ivan["id"], "bonus", 300, "Премия", svc.new_key(),
                           event_date=FUTURE).tx  # dated after the period — still settles (18.11)
    fine = finance.create(conn, owner, ivan["id"], "fine", None, "Прогул", svc.new_key(),
                          event_date=WEEK[0], units=2).tx  # 2 units × 120 = 240
    deduction = finance.create(conn, owner, ivan["id"], "deduction", 150, "Брак", svc.new_key()).tx
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1080}, {ivan["id"]})
    r = rows[ivan["id"]]
    # 1080 (9 шт) + 300 − 150 − 240 = 990; nothing hangs after the payout
    assert (r["bonuses"], r["deductions"], r["fines"]) == (300, 150, 240) and r["total"] == 990
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 1080}], [], [], svc.new_key())
    assert all(finance.get(conn, t["id"])["status"] == "offset" for t in (bonus, fine, deduction))


def test_a_fine_bigger_than_the_payout_eats_it_all_and_keeps_the_debt(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    fine = finance.create(conn, owner, ivan["id"], "fine", None, "Крупный штраф", svc.new_key(), units=42).tx
    assert fine["amount"] == 42 * 120  # 5040 ₽ — bigger than any payout below
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200}, {ivan["id"]})
    r = rows[ivan["id"]]
    assert r["total"] == 0 and r["carried_debt"] == 5040 - 1200
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 1200}], [], [], svc.new_key())
    left = finance.get(conn, fine["id"])
    assert left["status"] == "active" and left["amount"] == 3840  # what didn't fit stays, smaller
    # the next payout eats into the remainder again
    rows = rows_of(conn, FUTURE, FUTURE, {ivan["id"]: 2040}, {ivan["id"]})
    assert rows[ivan["id"]]["fines"] == 2040 and rows[ivan["id"]]["total"] == 0
    payouts.commit(conn, owner, "Зарплата 2", FUTURE, FUTURE, payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 2040}], [], [], svc.new_key())
    rows = rows_of(conn, FUTURE + timedelta(days=1), FUTURE + timedelta(days=1), {ivan["id"]: 4920}, {ivan["id"]})
    assert rows[ivan["id"]]["fines"] == 1800 and rows[ivan["id"]]["total"] == 3120


def test_manual_payout_applies_the_lazy_tax(conn, make_user):
    """09.12 (решение владельца, заменяет 19.11): ручная выплата считается от целых штук (сумма ÷ ставка, вниз);
    налог на лень применяется первым — min(штуки, копилка) по ставке лени; копилка списывается фиксацией."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    for i, fact in enumerate((10, 15, 5)):
        did_issued(conn, ivan, WEEK[i], fact)
    assert payouts.lazy_pool(conn, ivan["id"], 20, WEEK[-1]) == 30
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200}, {ivan["id"]})
    r = rows[ivan["id"]]
    # 1200 ₽ → 10 шт, копилка 30 → все 10 по ставке лени 100 = 1000
    assert r["lazy_units"] == 10 and r["full_units"] == 0 and r["pieces_pay"] == 1000 and r["total"] == 1000
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 1200}], [], [], svc.new_key())
    # 10 шт списаны; 12.12: сделанное не перезаписывается — копилка 30 − 10 = 20 (остаток ждёт оплаты)
    assert payouts.lazy_pool(conn, ivan["id"], 20, FUTURE) == 20
    rows = rows_of(conn, FUTURE, FUTURE, {ivan["id"]: 2400}, {ivan["id"]})
    assert rows[ivan["id"]]["lazy_units"] == 20 and rows[ivan["id"]]["pieces_pay"] == 2000
    payouts.commit(conn, owner, "Зарплата 2", FUTURE, FUTURE, payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 2400}], [], [], svc.new_key())
    assert payouts.lazy_pool(conn, ivan["id"], 20, FUTURE + timedelta(days=30)) == 0


def test_debts_settle_from_the_full_entered_amount(conn, make_user):
    """19.11 hotfix (the owner's case): a 1800 debt — fines and deductions — settles from the entered sum
    in full. 1500 pays off 1500 and leaves exactly 300; the payout after that closes the rest. A lazy pool
    sitting on the person changes nothing."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)  # 10 pieces in the pool — must not nibble at the entered sum
    fine = finance.create(conn, owner, ivan["id"], "fine", None, "Штраф", svc.new_key(), units=12).tx  # 12 × 120 = 1440
    deduction = finance.create(conn, owner, ivan["id"], "deduction", 360, "Вычет", svc.new_key()).tx
    # 1800 covers the whole debt: everything offsets, the person is paid nothing, nothing hangs
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1800}, {ivan["id"]})
    r = rows[ivan["id"]]
    assert (r["deductions"], r["fines"]) == (360, 1440) and r["carried_debt"] == 0 and r["total"] == 0
    # 24.11: the row carries the open debts (oldest first) so the wizard subtracts them live, as typed
    assert [t["id"] for t in r["open_debts"]] == [fine["id"], deduction["id"]]
    assert {t["type"] for t in r["open_debts"]} == {"fine", "deduction"}
    assert next(t for t in r["open_debts"] if t["type"] == "fine")["pieces"] == 12  # units of a fine come too
    # 1500 → 12 шт = 1440: the deduction goes first, the fine takes the rest — 360 of it stays as the debt
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1500}, {ivan["id"]})
    r = rows[ivan["id"]]
    assert (r["deductions"], r["fines"]) == (360, 1080) and r["carried_debt"] == 360 and r["total"] == 0
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 1500}], [], [], svc.new_key())
    assert finance.get(conn, deduction["id"])["status"] == "offset"
    left = finance.get(conn, fine["id"])
    assert left["status"] == "active" and left["amount"] == 360
    # the next payout of 360 (3 шт) closes the debt completely
    rows = rows_of(conn, FUTURE, FUTURE, {ivan["id"]: 360}, {ivan["id"]})
    assert rows[ivan["id"]]["fines"] == 360 and rows[ivan["id"]]["carried_debt"] == 0
    payouts.commit(conn, owner, "Зарплата 2", FUTURE, FUTURE, payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 360}], [], [], svc.new_key())
    assert finance.get(conn, fine["id"])["status"] == "offset"


# ---------------------------------------------------------------- the pools reset


def test_resetting_the_pools_wipes_the_past_for_everyone(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    free = person(conn, make_user, "Фря", network=north["id"])
    from app import rates

    rates.set_user_rates(conn, owner, free["id"], {"lazy_exempt": True}, svc.new_key())
    from app import rates

    free_threshold = rates.for_user(conn, free["id"])["lazy_threshold"]
    for u in (ivan, free):
        did_issued(conn, u, WEEK[0], 10)
    assert payouts.lazy_pool(conn, ivan["id"], 20, FUTURE) == 10
    assert payouts.lazy_pool(conn, free["id"], free_threshold, FUTURE) == 0  # exempt — never accumulates

    client = Http(conn)
    r = client.post("/api/admin/lazy-pool/reset", vera["telegram_id"])  # a trainer can't
    assert r.status_code == 403
    r = client.post("/api/admin/lazy-pool/reset", 999)
    assert r.status_code == 200 and date.fromisoformat(r.json()["since"]) == now_local().date()
    # the past is wiped for everyone; nothing accrues until new lazy days happen
    assert payouts.lazy_pool(conn, ivan["id"], 20, FUTURE) == 0
    tomorrow = now_local().date() + timedelta(days=1)
    did_issued(conn, ivan, tomorrow, 7)
    assert payouts.lazy_pool(conn, ivan["id"], 20, tomorrow + timedelta(days=30)) == 7
    did_issued(conn, free, tomorrow, 7)
    assert payouts.lazy_pool(conn, free["id"], free_threshold, tomorrow + timedelta(days=30)) == 0  # still exempt


def test_the_team_shows_each_persons_pool(conn, make_user):
    """The owner watches the pool in «Команда», next to bonuses, fines and deductions; the staff doesn't."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 10)  # a lazy day — 10 pieces into the pool
    client = Http(conn)
    r = client.inner.get("/api/admin/team", headers=headers(owner["telegram_id"]))
    assert r.status_code == 200
    items = {u["id"]: u for u in r.json()["items"]}
    assert items[ivan["id"]]["lazy_pool"] == 10 and items[petya["id"]]["lazy_pool"] == 0
    r = client.inner.get("/api/admin/team", headers=headers(vera["telegram_id"]))
    assert r.status_code == 200 and all("lazy_pool" not in u for u in r.json()["items"])


# ---------------------------------------------------------------- the bank list


def test_bank_text_puts_every_field_on_its_own_line(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 1200}, {"user_id": petya["id"], "amount": 800}], [], [],
                   svc.new_key())
    b = payouts.history(conn)[0]
    text = payouts.bank_text(payouts.batch(conn, b["id"]))
    # the phone and the amount are separate lines: a long tap copies one field, never «phone — сумма»
    assert "+7 900 000-00-00" in text.splitlines() and "1200 ₽" in text.splitlines()
    assert "— +7" not in text and "₽ —" not in text
    assert "🏦 Сбербанк — 2 чел. — 1920 ₽" in text.splitlines()
    assert text.strip().endswith("Всего к выплате: 1920 ₽")


class Http:
    """A tiny TestClient stand-in for one-off posts."""

    def __init__(self, conn):
        from fastapi.testclient import TestClient

        self.inner = TestClient(create_app(conn, Notifier(Recorder(), conn)))

    def post(self, path, tg_id):
        return self.inner.post(path, json={"idempotency_key": key()}, headers=headers(tg_id))

    def post_raw(self, path, tg_id, data: bytes, content_type="image/png"):
        return self.inner.post(path, content=data, headers={**headers(tg_id), "Content-Type": content_type})


# ---------------------------------------------------------------- 30.11: «Показывать заблокированных»


def test_blocked_are_hidden_by_default_and_shown_with_the_toggle(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, petya, WEEK[0], 10)
    finance.create(conn, owner, ivan["id"], "deduction", 1440, "Вычет", svc.new_key())
    finance.create(conn, owner, ivan["id"], "fine", None, "Штраф", svc.new_key(), units=23)  # 23 × 120 = 2760
    svc.set_account_state(conn, owner, ivan["id"], "blocked", "Долг", svc.new_key())
    default = rows_of(conn, WEEK[0], WEEK[-1], {}, set())
    assert ivan["id"] not in default and petya["id"] in default
    shown = {r["user_id"]: r for r in payouts.calculate(conn, WEEK[0], WEEK[-1], payouts.Rates.from_dict(None),
                                                        None, {}, set(), show_blocked=True)}
    assert shown[ivan["id"]]["blocked"] is True
    assert sum(t["amount"] for t in shown[ivan["id"]]["open_debts"]) == 4200
    assert shown[petya["id"]]["blocked"] is False


def test_a_blocked_person_with_nothing_to_pay_stays_out(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    svc.set_account_state(conn, owner, petya["id"], "blocked", "Ушёл", svc.new_key())
    shown = {r["user_id"]: r for r in payouts.calculate(conn, WEEK[0], WEEK[-1], payouts.Rates.from_dict(None),
                                                        None, {}, set(), show_blocked=True)}
    assert petya["id"] not in shown  # no shifts, no money — nothing to pay


def test_a_payout_settles_a_blocked_persons_debt(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    ded = finance.create(conn, owner, ivan["id"], "deduction", 1440, "Вычет", svc.new_key()).tx
    fine = finance.create(conn, owner, ivan["id"], "fine", None, "Штраф", svc.new_key(), units=23).tx  # 2760
    svc.set_account_state(conn, owner, ivan["id"], "blocked", "Долг", svc.new_key())
    batch = payouts.commit(conn, owner, "Долг Сабира", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 4200}], [], [], svc.new_key())
    item = next(i for i in batch["items"] if i["user_id"] == ivan["id"])
    assert item["total"] == 0 and item["deductions"] == 1440 and item["fines"] == 2760
    assert finance.get(conn, ded["id"])["status"] == "offset"
    assert finance.get(conn, fine["id"])["status"] == "offset"
    # editing the same payout keeps the blocked person and recalculates
    payouts.edit(conn, owner, batch["id"], [{"user_id": ivan["id"], "amount": 5000}], svc.new_key())
    item = next(i for i in payouts.batch(conn, batch["id"])["items"] if i["user_id"] == ivan["id"])
    assert item["total"] == 720  # 5000 → 41 шт = 4920 − 4200


def test_preview_show_blocked_over_http(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    finance.create(conn, owner, ivan["id"], "deduction", 1440, "Вычет", svc.new_key())
    svc.set_account_state(conn, owner, ivan["id"], "blocked", "Долг", svc.new_key())
    client = Http(conn)
    body = {"date_from": WEEK[0].isoformat(), "date_to": WEEK[-1].isoformat(), "network_id": north["id"],
            "manual": True, "amounts": {}, "included": []}
    r = client.inner.post("/api/admin/payouts/preview", json=body, headers=headers(owner["telegram_id"]))
    assert r.status_code == 200 and ivan["id"] not in {x["user_id"] for x in r.json()["rows"]}
    r = client.inner.post("/api/admin/payouts/preview", json={**body, "show_blocked": True},
                          headers=headers(owner["telegram_id"]))
    rows = {x["user_id"]: x for x in r.json()["rows"]}
    assert r.status_code == 200 and rows[ivan["id"]]["blocked"] is True


def test_wizard_lists_every_active_person(conn, make_user):
    """12.12 (просьба владельца): в мастере всегда вся действующая команда — кто в периоде не работал, сидит ниже
    без галочки. Раньше строки не было вовсе: сумму вписать некуда, а подставленная по фото сумма приходила в первый
    живой пересчёт без галочки этого человека — тренерские отставали до «Пересчитать»."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, petya, WEEK[0], 10)
    idle = person(conn, make_user, "Лень", network=north["id"])  # «Не работаю», но доступ к боту есть
    conn.execute("UPDATE users SET work_status = 'not_working' WHERE id = ?", (idle["id"],))
    hidden = person(conn, make_user, "Тайнин", network=north["id"])
    svc.set_user_hidden(conn, owner, hidden["id"], True, svc.new_key())
    left = person(conn, make_user, "Ушёл", network=north["id"])
    svc.set_account_state(conn, owner, left["id"], "blocked", "Ушёл", svc.new_key())
    client = Http(conn)
    body = {"date_from": WEEK[0].isoformat(), "date_to": WEEK[-1].isoformat(), "network_id": north["id"],
            "manual": True, "amounts": {}, "included": []}

    def preview(**extra):
        r = client.inner.post("/api/admin/payouts/preview", json={**body, **extra}, headers=headers(owner["telegram_id"]))
        assert r.status_code == 200, r.text
        return {x["user_id"]: x for x in r.json()["rows"]}

    rows = preview()
    assert {ivan["id"], petya["id"], vera["id"], idle["id"]} <= set(rows)  # Иван в периоде не работал — всё равно в списке
    assert hidden["id"] not in rows and left["id"] not in rows  # скрытый — никогда; заблокированный — только с галочкой
    assert rows[ivan["id"]]["total"] == 0 and rows[ivan["id"]]["entered_amount"] == 0
    assert left["id"] not in preview(show_blocked=True)  # и с галочкой: удерживать нечего
    # сумма «по фото» человеку без работы в периоде сразу доходит до тренера, когда он отмечен
    rows = preview(amounts={str(ivan["id"]): 1200}, included=[ivan["id"]])
    assert rows[vera["id"]]["team_volume"] == 10 and rows[vera["id"]]["commission"] == 100
    # фиксация — по-прежнему: отмеченный, у которого нет ничего, требует сумму
    with pytest.raises(svc.ServiceError) as e:
        payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                       [{"user_id": idle["id"], "amount": None}], [], [], svc.new_key())
    assert e.value.code == "amount_required"
