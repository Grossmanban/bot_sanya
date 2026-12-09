"""09.12: факт выплаченного периода — реально оплаченные штуки (сумма после вычета долгов ÷ ставка,
округление вниз), корректировка только вниз и пропорционально по сменам; исходники в событиях;
миграция 65 пересчитывает все прошлые выплаты; недели LADDER пересчитываются."""

import json

from app import app_settings, db, finance, payouts
from app import services as svc

from .test_api import key
from .test_payouts_manual import world
from .test_rates import WEEK, did


def facts(conn, uid):
    return [r["fact_volume"] for r in conn.execute(
        "SELECT fact_volume FROM shifts WHERE user_id = ? ORDER BY id", (uid,))]


def commit_ivan(conn, owner, north, ivan, amount):
    return payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                          [{"user_id": ivan["id"], "amount": amount}], [], [], key())


def test_commit_corrects_facts_down_to_paid(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    did(conn, ivan, WEEK[1], 100)  # в отчётах 200 штук
    commit_ivan(conn, owner, north, ivan, 18000)  # 18000 ÷ 120 = 150 оплачено
    assert facts(conn, ivan["id"]) == [75, 75]
    ev = conn.execute("SELECT * FROM event_logs WHERE event_type = 'FACT_CORRECTED_BY_PAYOUT'").fetchone()
    assert ev["user_id"] == ivan["id"]
    payload = json.loads(ev["new_value"])
    assert payload["reported"] == 200 and payload["paid"] == 150
    assert payload["shifts"][0]["was"] == 100 and payload["shifts"][0]["now"] == 75


def test_debts_reduce_paid_units(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    did(conn, ivan, WEEK[1], 100)
    finance.create(conn, owner, ivan["id"], "fine", None, "Прогул", key(), units=25)  # 3000 ₽
    commit_ivan(conn, owner, north, ivan, 18000)  # (18000 − 3000) ÷ 120 = 125
    f = facts(conn, ivan["id"])
    assert sum(f) == 125 and f == [63, 62]  # остаток — первой смене


def test_paid_more_than_reported_keeps_facts(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 50)
    did(conn, ivan, WEEK[1], 50)
    commit_ivan(conn, owner, north, ivan, 24000)  # 200 штук > 100 в отчётах — факт не поднимаем
    assert facts(conn, ivan["id"]) == [50, 50]
    assert conn.execute("SELECT COUNT(*) FROM event_logs WHERE event_type = 'FACT_CORRECTED_BY_PAYOUT'").fetchone()[0] == 0


def test_trainer_without_amount_keeps_facts(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, vera, WEEK[0], 40)
    did(conn, ivan, WEEK[0], 100)
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": vera["id"], "amount": 0}, {"user_id": ivan["id"], "amount": 6000}], [], [], key())
    assert facts(conn, vera["id"]) == [40]  # её сумма 0 — факт не трогаем
    assert facts(conn, ivan["id"]) == [50]  # 6000 ÷ 120 = 50 < 100


def test_ladder_week_recomputed(conn, make_user):
    app_settings.update(conn, {"ladder_enabled": True})
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 100)
    did(conn, ivan, WEEK[1], 100)
    commit_ivan(conn, owner, north, ivan, 18000)
    row = conn.execute("SELECT done FROM ladder_weeks WHERE user_id = ?", (ivan["id"],)).fetchone()
    assert row["done"] == 150


def test_backfill_migration(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 200)
    batch = commit_ivan(conn, owner, north, ivan, 24000)  # 200 штук = факт, без корректировки
    bid = batch["id"]
    # старая выплата: оплачено меньше факта (18000 ÷ 120 = 150)
    conn.execute("UPDATE payout_items SET entered_amount = 18000, entered_units = 150 WHERE batch_id = ?", (bid,))
    db._paid_facts_backfill(conn)
    assert facts(conn, ivan["id"]) == [150]
    db._paid_facts_backfill(conn)  # идемпотентно
    assert facts(conn, ivan["id"]) == [150]
    # долги той выплаты тоже вычитаются: (18000 − 3000) ÷ 120 = 125
    conn.execute("UPDATE shifts SET fact_volume = 200 WHERE user_id = ?", (ivan["id"],))
    conn.execute("UPDATE payout_items SET fines = 3000 WHERE batch_id = ?", (bid,))
    db._paid_facts_backfill(conn)
    assert facts(conn, ivan["id"]) == [125]
    # аннулированная выплата не пересчитывается
    conn.execute("UPDATE shifts SET fact_volume = 200 WHERE user_id = ?", (ivan["id"],))
    conn.execute("UPDATE payout_batches SET status = 'annulled' WHERE id = ?", (bid,))
    db._paid_facts_backfill(conn)
    assert facts(conn, ivan["id"]) == [200]
