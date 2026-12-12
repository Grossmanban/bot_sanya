"""12.12 (заменяет правило 09.12 «факт = оплаченное»): три показателя раздельно — план (volume),
сделанные (fact_volume из отчёта, выплатой НЕ перезаписывается) и оплаченные (paid_volume — штуки,
реально оплаченные выплатой: (сумма − штрафы − вычеты) ÷ ставка, одно округление вниз, пропорционально
по сменам периода). Аннулирование/правка убирают оплаченное, сделанное не трогают; LADDER не пересчитывается."""

import json

from app import app_settings, db, finance, payouts
from app import services as svc

from .test_api import key
from .test_payouts_manual import world
from .test_rates import WEEK, did


def facts(conn, uid):
    return [r["fact_volume"] for r in conn.execute(
        "SELECT fact_volume FROM shifts WHERE user_id = ? ORDER BY id", (uid,))]


def paid(conn, uid):
    return [r["paid_volume"] for r in conn.execute(
        "SELECT paid_volume FROM shifts WHERE user_id = ? ORDER BY id", (uid,))]


def commit_ivan(conn, owner, north, ivan, amount):
    return payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                          [{"user_id": ivan["id"], "amount": amount}], [], [], key())


def test_commit_records_paid_without_touching_facts(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    did(conn, ivan, WEEK[1], 100)  # в отчётах 200 штук
    commit_ivan(conn, owner, north, ivan, 18000)  # 18000 ÷ 120 = 150 оплачено
    assert facts(conn, ivan["id"]) == [100, 100]  # сделанное — как в отчётах
    assert paid(conn, ivan["id"]) == [75, 75]  # оплаченное — отдельно, пропорционально
    ev = conn.execute("SELECT * FROM event_logs WHERE event_type = 'PAID_RECORDED_BY_PAYOUT'").fetchone()
    assert ev["user_id"] == ivan["id"]
    payload = json.loads(ev["new_value"])
    assert payload["reported"] == 200 and payload["paid"] == 150
    assert payload["shifts"][0]["paid"] == 75


def test_debts_reduce_paid_units(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    did(conn, ivan, WEEK[1], 100)
    finance.create(conn, owner, ivan["id"], "fine", None, "Прогул", key(), units=25)  # 3000 ₽
    commit_ivan(conn, owner, north, ivan, 18000)  # (18000 − 3000) ÷ 120 = 125
    assert facts(conn, ivan["id"]) == [100, 100]
    p = paid(conn, ivan["id"])
    assert sum(p) == 125 and p == [63, 62]  # остаток — первой смене


def test_paid_more_than_reported_recorded_as_is(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 50)
    did(conn, ivan, WEEK[1], 50)
    commit_ivan(conn, owner, north, ivan, 24000)  # 200 штук > 100 в отчётах — оплаченное фиксируем как есть
    assert facts(conn, ivan["id"]) == [50, 50]
    assert paid(conn, ivan["id"]) == [100, 100]


def test_trainer_without_amount_has_no_paid_mark(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, vera, WEEK[0], 40)
    did(conn, ivan, WEEK[0], 100)
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": vera["id"], "amount": 0}, {"user_id": ivan["id"], "amount": 6000}], [], [], key())
    assert paid(conn, vera["id"]) == [None]  # её сумма 0 — оплаченного нет
    assert facts(conn, ivan["id"]) == [100]
    assert paid(conn, ivan["id"]) == [50]  # 6000 ÷ 120 = 50


def test_ladder_week_not_recomputed(conn, make_user):
    from app import ladder

    app_settings.update(conn, {"ladder_enabled": True})
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    did(conn, ivan, WEEK[1], 100)
    for s in conn.execute("SELECT * FROM shifts WHERE user_id = ?", (ivan["id"],)):
        ladder.touch_shift_week(conn, dict(s))
    commit_ivan(conn, owner, north, ivan, 18000)
    row = conn.execute("SELECT done FROM ladder_weeks WHERE user_id = ?", (ivan["id"],)).fetchone()
    assert row["done"] == 200  # недели считают сделанное, выплата его не меняет


def test_edit_replaces_paid_marks(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    did(conn, ivan, WEEK[1], 100)
    b = commit_ivan(conn, owner, north, ivan, 18000)  # 150 → [75, 75]
    payouts.edit(conn, owner, b["id"], [{"user_id": ivan["id"], "include": True, "amount": 12000}],
                 key(), "Меньше")  # 100 → [50, 50]
    assert facts(conn, ivan["id"]) == [100, 100]
    assert paid(conn, ivan["id"]) == [50, 50]


def test_backfill_migration(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 200)
    batch = commit_ivan(conn, owner, north, ivan, 24000)  # 200 штук = факт
    bid = batch["id"]
    conn.execute("UPDATE shifts SET paid_volume = NULL WHERE user_id = ?", (ivan["id"],))
    # старая выплата: оплачено меньше факта (18000 ÷ 120 = 150)
    conn.execute("UPDATE payout_items SET entered_amount = 18000, entered_units = 150 WHERE batch_id = ?", (bid,))
    db._paid_volume_backfill(conn)
    assert facts(conn, ivan["id"]) == [200]
    assert paid(conn, ivan["id"]) == [150]
    db._paid_volume_backfill(conn)  # идемпотентно
    assert paid(conn, ivan["id"]) == [150]
    # долги той выплаты тоже вычитаются: (18000 − 3000) ÷ 120 = 125
    conn.execute("UPDATE payout_items SET fines = 3000 WHERE batch_id = ?", (bid,))
    db._paid_volume_backfill(conn)
    assert paid(conn, ivan["id"]) == [125]
    # аннулированная выплата не пересчитывается
    conn.execute("UPDATE shifts SET paid_volume = NULL WHERE user_id = ?", (ivan["id"],))
    conn.execute("UPDATE payout_batches SET status = 'annulled' WHERE id = ?", (bid,))
    db._paid_volume_backfill(conn)
    assert paid(conn, ivan["id"]) == [None]
