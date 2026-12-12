"""10.12 (просьба заказчика «пройтись по багам, особенно с выплатами и расчётами»): деньги, которые считались
дважды или терялись.

- штраф, который «Погасить» или выплата уже удержали, — история: новое решение по той же смене не начисляет его
  заново (включая сумму штрафа окончательной отмены) и не ставит «Без штрафа» поверх удержанного;
- выплата «Алисы»/«Яндекс Плюса», которой не хватило на весь долг, оставляет остаток — как обычная выплата;
- отмена версии выплаты возвращает долгу съеденную часть;
- вычет, снятый после частичного удержания, возвращает тренеру и удержанное;
- правка выплаты заново приводит факт к оплаченным штукам; аннулирование и уход человека из выплаты возвращают факт;
- «Переплата» при аннулировании пишется той же транзакцией, какой бы большая она ни была;
- отчёт, отправленный на доработку или оштрафованный, больше не приносит надбавку за точку;
- повторный запрос возвращает собственную запись журнала, а не последнюю."""

import json
from datetime import timedelta

import pytest

from app import alice, finance, payouts, products, reports
from app import services as svc
from app.timeutil import now_local

from .conftest import requisites
from .test_alice import FORUM, ForumBot, full_run
from .test_api import key
from .test_features import THU, report, run, shift
from .test_paid_facts import commit_ivan, facts
from .test_payouts_manual import world as team
from .test_points_assign import bonuses, europa, shift as on_point, world
from .test_rates import WEEK, did


def refusal(call, code):
    with pytest.raises(svc.ServiceError) as e:
        call()
    assert e.value.code == code, e.value.message
    return e.value.message


# ---------------------------------------------------------------- a fine that is already taken is history


def test_a_fine_a_payout_already_took_is_not_made_again(conn, make_user):
    w = world(conn, make_user)
    owner, ivan = w["owner"], w["ivan"]
    s = shift(conn, ivan)
    report(conn, ivan, s, 25)
    reports.review_fine(conn, owner, s["id"], 3, "Повтор фото", key())
    [fine] = finance.linked(conn, s["id"], ("review_fine",))
    requisites(conn, ivan)
    # the payout is smaller than the fine (1 unit = 120 ₽ against 3): it eats a part, the rest stays
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), None,
                   [{"user_id": ivan["id"], "amount": 120}], [], [], key())
    left = finance.get(conn, fine["id"])
    assert (left["status"], left["amount"]) == ("active", 240) and finance._taken(conn, left) == 120
    # a new decision about the same report — refused, not a second fine next to the first
    message = refusal(lambda: reports.review_fine(conn, owner, s["id"], 5, "Другая причина", key()), "fine_taken")
    assert "120 ₽" in message
    assert [t["id"] for t in finance.linked(conn, s["id"], ("review_fine",))] == [fine["id"]]
    assert finance.get(conn, fine["id"])["amount"] == 240 and finance.balance(conn, ivan["id"])["balance"] == -240
    # the next payout (another period) takes the rest; the whole of it is known as taken
    later = [WEEK[-1] + timedelta(days=i) for i in range(1, 8)]
    payouts.commit(conn, owner, "Зарплата 2", later[0], later[-1], payouts.Rates.from_dict(None), None,
                   [{"user_id": ivan["id"], "amount": 240}], [], [], key())
    whole = finance.get(conn, fine["id"])
    assert whole["status"] == "offset" and finance._taken(conn, whole) == 360
    refusal(lambda: reports.review_fine(conn, owner, s["id"], 1, "Смягчить", key()), "fine_taken")
    assert [t["id"] for t in finance.linked(conn, s["id"], ("review_fine",))] == [fine["id"]]


def test_the_amount_of_a_final_cancellation_is_not_changed_once_the_fine_is_paid(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user()
    s = shift(conn, u)
    conn.execute("UPDATE shifts SET status = 'finally_cancelled' WHERE id = ?", (s["id"],))
    svc.set_penalty(conn, s["id"], 1000, 999)
    [fine] = finance.linked(conn, s["id"], ("final_cancel",))
    # not taken yet: the amount may be changed, and zero takes the fine away
    svc.set_penalty(conn, s["id"], 1500, 999, override=True)
    assert finance.get(conn, fine["id"])["amount"] == 1500
    # «Погасить» — the person paid; before, a new amount switched the fine back to active (a second charge)
    finance.pay_all(conn, owner, u["id"], svc.new_key())
    refusal(lambda: svc.set_penalty(conn, s["id"], 2000, 999, override=True), "fine_taken")
    refusal(lambda: svc.set_penalty(conn, s["id"], 0, 999, override=True), "fine_taken")  # …and zero marked it «Без штрафа»
    got = finance.get(conn, fine["id"])
    assert (got["status"], got["amount"]) == ("paid", 1500) and svc.get_shift(conn, s["id"])["penalty_amount"] == 1500
    assert finance.balance(conn, u["id"])["balance"] == 0


def test_a_final_cancellation_fine_partly_eaten_by_a_payout_is_known_from_the_journal(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user()
    s = shift(conn, u)
    conn.execute("UPDATE shifts SET status = 'finally_cancelled' WHERE id = ?", (s["id"],))
    svc.set_penalty(conn, s["id"], 1000, 999)
    [fine] = finance.linked(conn, s["id"], ("final_cancel",))
    requisites(conn, u)
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), None,
                   [{"user_id": u["id"], "amount": 360}], [], [], key())  # 3 units — less than the fine
    left = finance.get(conn, fine["id"])
    # a fine in rubles has no pieces: the eaten part is read from the journal (TX_PARTIAL)
    assert (left["status"], left["amount"]) == ("active", 640)
    assert finance._taken(conn, left) == 360
    message = refusal(lambda: svc.set_penalty(conn, s["id"], 0, 999, override=True), "fine_taken")
    assert "360 ₽" in message and finance.get(conn, fine["id"])["amount"] == 640


def test_a_deduction_cancelled_after_a_payout_ate_part_of_the_trainers_share_returns_that_part(conn, make_user):
    owner, north, vera, ivan, petya = team(conn, make_user)
    own, trainer = finance.piece_deduction(conn, owner, ivan["id"], WEEK[0], 20, "Форма", svc.new_key())
    assert trainer["user_id"] == vera["id"] and trainer["amount"] == 20 * trainer["rate"] > 120
    # Vera's payout is smaller than her deduction: the payout eats what it has, the rest stays open
    payouts.commit(conn, owner, "Тренер", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": vera["id"], "amount": 120}], [], [], key())
    left = finance.get(conn, trainer["id"])
    assert (left["status"], left["amount"]) == ("active", trainer["amount"] - 120)
    # the owner cancels Ivan's deduction: Vera's open part is cancelled, the eaten part comes back as a bonus
    finance.cancel(conn, owner, own["id"], "Ошибка", svc.new_key())
    assert finance.get(conn, trainer["id"])["status"] == "cancelled"
    back = finance.journal(conn, user_id=vera["id"], types=("bonus",))
    assert [(t["amount"], t["linked_tx_id"]) for t in back] == [(120, own["id"])]
    assert finance.balance(conn, vera["id"])["balance"] == 120


# ---------------------------------------------------------------- «Алиса»: a debt the payout couldn't cover


def alice_task(conn, owner, u):
    alice.connect_forum(conn, FORUM, "Отчёты Алиса")
    products.set_access(conn, owner, u["id"], "alice", True, svc.new_key())
    qr = alice.create_qr(conn, owner, "local:a.png", "A", svc.new_key())
    alice.assign(conn, owner, qr["id"], u["id"], True, svc.new_key())
    task = run(alice.deliver(conn, ForumBot(), full_run(conn, u)["id"]))
    alice.moderate(conn, owner, task["id"], True, None, svc.new_key())
    return qr


def test_an_alice_payout_that_cannot_cover_the_debt_leaves_the_rest(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Иван")
    qr = alice_task(conn, owner, u)
    debt = finance.create(conn, owner, u["id"], "deduction", 10_000, "Форма", svc.new_key()).tx
    requisites(conn, u)
    today = now_local().date()
    plan = alice.reconcile(conn, today, today, {qr["id"]: 1})
    base = plan["pay"][0]["amount"]
    assert base < debt["amount"] and plan["pay"][0]["partial"] == {debt["id"]: 10_000 - base}
    batch_id, _ = alice.commit_payout(conn, owner, "Алиса", today, today, {qr["id"]: 1}, [], svc.new_key())
    # before: the debt kept the whole sum and the next payout took it in full again
    left = finance.get(conn, debt["id"])
    assert (left["status"], left["amount"]) == ("active", 10_000 - base) and finance._taken(conn, left) == base
    # the same payout edited: the debt is whole again for the new version, and what it eats is counted once
    alice.edit_payout(conn, owner, batch_id, {qr["id"]: 1}, svc.new_key())
    again = finance.get(conn, debt["id"])
    assert (again["status"], again["amount"]) == ("active", 10_000 - base)
    assert finance._taken(conn, again) == base  # the undone version's line doesn't add up
    assert sum(i["deductions"] for i in payouts.batch(conn, batch_id)["items"]) == base
    # annulled: the debt is whole and nothing is taken
    payouts.annul(conn, owner, batch_id, "Ошибка", False, svc.new_key())
    whole = finance.get(conn, debt["id"])
    assert whole["amount"] == 10_000 and finance._taken(conn, whole) == 0


# ---------------------------------------------------------------- the facts of a changed payout


def test_an_edited_payout_replaces_paid_marks_and_a_person_who_leaves_loses_them(conn, make_user):
    owner, north, vera, ivan, petya = team(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    did(conn, ivan, WEEK[1], 100)

    def paid_marks():
        return [r["paid_volume"] for r in conn.execute(
            "SELECT paid_volume FROM shifts WHERE user_id = ? ORDER BY id", (ivan["id"],))]

    b = commit_ivan(conn, owner, north, ivan, 18000)  # 150 units of 200
    assert facts(conn, ivan["id"]) == [100, 100]  # 12.12: сделанное не перезаписывается
    assert paid_marks() == [75, 75]
    # the new version pays less — the paid marks follow it
    payouts.edit(conn, owner, b["id"], [{"user_id": ivan["id"], "amount": 9000}], key())  # 75 units
    assert paid_marks() == [38, 37]
    # the new version pays more than the reports — the paid pieces are recorded as they are
    payouts.edit(conn, owner, b["id"], [{"user_id": ivan["id"], "amount": 24000}], key())
    assert paid_marks() == [100, 100]
    # lowered again, then Ivan leaves the payout — his paid marks are cleared, the fact untouched
    payouts.edit(conn, owner, b["id"], [{"user_id": ivan["id"], "amount": 6000}], key())
    assert paid_marks() == [25, 25]  # 50 units of 200
    payouts.edit(conn, owner, b["id"], [{"user_id": vera["id"], "amount": 0}], key())
    assert paid_marks() == [None, None]
    assert facts(conn, ivan["id"]) == [100, 100]
    assert {i["user_id"] for i in payouts.batch(conn, b["id"])["items"]} == {vera["id"]}


def test_an_annulled_payout_clears_its_paid_marks(conn, make_user):
    from app import app_settings, ladder

    app_settings.update(conn, {"ladder_enabled": True})
    owner, north, vera, ivan, petya = team(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    did(conn, ivan, WEEK[1], 100)
    for s in conn.execute("SELECT * FROM shifts WHERE user_id = ?", (ivan["id"],)):
        ladder.touch_shift_week(conn, dict(s))
    b = commit_ivan(conn, owner, north, ivan, 18000)
    # 12.12: сделанное не перезаписывается — оплаченное (150) фиксируется отдельно
    assert facts(conn, ivan["id"]) == [100, 100]
    paid = [r["paid_volume"] for r in conn.execute("SELECT paid_volume FROM shifts WHERE user_id = ? ORDER BY id", (ivan["id"],))]
    assert paid == [75, 75]
    assert conn.execute("SELECT done FROM ladder_weeks WHERE user_id = ?", (ivan["id"],)).fetchone()["done"] == 200
    # the payout is gone — its paid marks are cleared, the reported fact was never touched
    payouts.annul(conn, owner, b["id"], "Ошибка в периоде", False, key())
    assert facts(conn, ivan["id"]) == [100, 100]
    assert conn.execute("SELECT COUNT(*) FROM shifts WHERE user_id = ? AND paid_volume IS NOT NULL", (ivan["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT done FROM ladder_weeks WHERE user_id = ?", (ivan["id"],)).fetchone()["done"] == 200
    cleared = conn.execute("SELECT COUNT(*) FROM event_logs WHERE event_type = 'PAID_CLEARED_BY_PAYOUT'").fetchone()[0]
    assert cleared == 1
    # a new payout records its own paid pieces; a hand-made fact change is untouched by the annul
    second = commit_ivan(conn, owner, north, ivan, 12000)  # 100 units: [50, 50]
    first_shift = conn.execute("SELECT id FROM shifts WHERE user_id = ? ORDER BY id LIMIT 1", (ivan["id"],)).fetchone()[0]
    conn.execute("UPDATE shifts SET fact_volume = 80 WHERE id = ?", (first_shift,))
    payouts.annul(conn, owner, second["id"], "Ошибка", False, key())
    assert facts(conn, ivan["id"]) == [80, 100]  # the hand-made 80 stays
    assert conn.execute("SELECT COUNT(*) FROM shifts WHERE user_id = ? AND paid_volume IS NOT NULL", (ivan["id"],)).fetchone()[0] == 0


def test_an_annulment_with_the_money_sent_always_writes_the_overpayment(conn, make_user):
    owner, north, vera, ivan, petya = team(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    # more than a manual deduction may be (1 000 000): before, the annulment was saved and the deduction failed
    b = commit_ivan(conn, owner, north, ivan, 1_500_000)
    _, made = payouts.annul(conn, owner, b["id"], "Не та выплата", True, key())
    assert [(t["type"], t["user_id"], t["amount"]) for t in made] == [("deduction", ivan["id"], 1_500_000)]
    assert finance.balance(conn, ivan["id"])["deductions"] == 1_500_000
    assert payouts.batch(conn, b["id"])["status"] == "annulled"


def test_a_repeated_request_answers_with_its_own_entry(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user()
    k = key()
    fine = finance.create(conn, owner, u["id"], "fine", None, "Опоздание", k, units=1).tx
    finance.create(conn, owner, u["id"], "bonus", 500, "Помощь команде", key())
    again = finance.create(conn, owner, u["id"], "fine", None, "Опоздание", k, units=1)  # the same request twice
    assert again.changed is False and again.tx["id"] == fine["id"]  # before: the bonus came back as «the fine»
    k2 = key()
    [own] = finance.piece_deduction(conn, owner, u["id"], WEEK[0], 2, "Форма", k2)
    finance.create(conn, owner, u["id"], "fine", None, "Ещё штраф", key(), units=1)
    assert [t["id"] for t in finance.piece_deduction(conn, owner, u["id"], WEEK[0], 2, "Форма", k2)] == [own["id"]]


# ---------------------------------------------------------------- the allowance follows the approval


def test_a_report_sent_back_or_fined_no_longer_carries_the_allowance(conn, make_user):
    w = world(conn, make_user)
    owner, ivan = w["owner"], w["ivan"]
    europa(conn, owner)
    s = on_point(conn, ivan, THU)
    report(conn, ivan, s, 28)
    reports.review(conn, owner, s["id"], "approve", key())
    [bonus] = bonuses(conn, s["id"])
    assert bonus["amount"] == 1000 and finance.balance(conn, ivan["id"])["bonuses"] == 1000
    # sent back for fixing: the day is not approved any more — the allowance goes with the approval
    reports.review(conn, owner, s["id"], "return", key(), comment="Фото не то")
    assert finance.get(conn, bonus["id"])["status"] == "cancelled" and finance.balance(conn, ivan["id"])["bonuses"] == 0
    # approved again — the allowance is made again
    report(conn, ivan, s, 28)
    reports.review(conn, owner, s["id"], "approve", key())
    [second] = [t for t in bonuses(conn, s["id"]) if t["status"] == "active"]
    assert second["amount"] == 1000 and second["id"] != bonus["id"]
    # fined instead of approved — the allowance is taken away the same way
    reports.review(conn, owner, s["id"], "fine", key(), units=2, comment="Повтор фото")
    assert finance.get(conn, second["id"])["status"] == "cancelled"
    assert finance.balance(conn, ivan["id"])["bonuses"] == 0 and finance.balance(conn, ivan["id"])["fines"] == 240


def test_an_allowance_annulled_by_hand_is_not_revived_by_a_repeated_approval(conn, make_user):
    w = world(conn, make_user)
    owner, ivan = w["owner"], w["ivan"]
    europa(conn, owner)
    s = on_point(conn, ivan, THU)
    report(conn, ivan, s, 28)
    reports.review(conn, owner, s["id"], "approve", key())
    [bonus] = bonuses(conn, s["id"])
    finance.cancel(conn, owner, bonus["id"], "Не положено", key())  # the owner's decision
    reports.review(conn, owner, s["id"], "return", key(), comment="Переделай")
    report(conn, ivan, s, 28)
    assert reports.review(conn, owner, s["id"], "approve", key()).changed
    assert bonuses(conn, s["id"]) == [] and finance.balance(conn, ivan["id"])["bonuses"] == 0
