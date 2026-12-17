"""09.12: новое правило налога на лень — день копится только когда факт < порога И факт < личного запроса
И команде выдали не меньше запрошенного (без выдачи — не копится). Ручная выплата применяет налог первым
и списывает копилку фиксацией; уведомление сотруднику — с математикой; история налога — с причинами."""

import asyncio
from datetime import timedelta

from app import finance, payouts
from app import services as svc
from app.notify import Notifier

from .test_api import key
from .test_payouts_manual import rows_of, world
from .test_rates import WEEK, did, did_issued
from .test_tz2810_access import Recorder


class Rec(Recorder):
    async def send_document(self, chat_id, document, filename=None, caption=None, **kw):
        self.sent.append((chat_id, caption or ""))


def issued(conn, day, actual):
    conn.execute(
        "INSERT INTO day_actuals (day, actual, plan, met, set_by, set_at) VALUES (?, ?, ?, 1, 999, 't') "
        "ON CONFLICT(day) DO UPDATE SET actual = excluded.actual", (day.isoformat(), actual, actual))


def test_accrual_needs_issued_volume(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)  # план 20, выдача не внесена
    assert payouts.lazy_pool(conn, ivan["id"], 20, WEEK[-1]) == 0
    issued(conn, WEEK[0], 15)  # выдали меньше запрошенного
    assert payouts.lazy_pool(conn, ivan["id"], 20, WEEK[-1]) == 0
    issued(conn, WEEK[0], 20)  # выдали весь объём
    assert payouts.lazy_pool(conn, ivan["id"], 20, WEEK[-1]) == 10


def test_accrual_needs_below_own_plan_and_threshold(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 25, plan=30)  # 25 >= порога 20 — не копится
    assert payouts.lazy_pool(conn, ivan["id"], 20, WEEK[-1]) == 0
    did_issued(conn, ivan, WEEK[1], 15, plan=30)  # 15 < 20 и < 30 — копится
    assert payouts.lazy_pool(conn, ivan["id"], 20, WEEK[-1]) == 15
    did_issued(conn, ivan, WEEK[2], 30, plan=30)  # факт = запрос — не копится
    assert payouts.lazy_pool(conn, ivan["id"], 20, WEEK[-1]) == 15


def test_manual_lazy_then_fines_and_writeoff(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 9)  # копилка 9
    finance.create(conn, owner, ivan["id"], "fine", None, "Штраф", key(), units=1)  # 120 ₽
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1080}, {ivan["id"]})
    r = rows[ivan["id"]]
    assert r["lazy_units"] == 9 and r["pieces_pay"] == 900  # 9 шт × 100 — налог первым
    assert r["fines"] == 120 and r["total"] == 780  # штраф гасится с уменьшенной выплаты
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 1080}], [], [], key())
    item = next(i for i in batch["items"] if i["user_id"] == ivan["id"])
    assert item["lazy_units"] == 9 and item["total"] == 780
    assert payouts.lazy_pool(conn, ivan["id"], 20, WEEK[-1] + timedelta(days=30)) == 0  # копилка списана


def test_receipt_shows_the_math(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 9)
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 1080}], [], [], key())
    rec = Rec()
    asyncio.run(Notifier(rec, conn).payout_committed(batch, owner))
    msg = next(t for c, t in rec.sent if c == ivan["telegram_id"]).replace("\xa0", " ")
    # 12.12 (просьба владельца, ТЗ §1.2): по-человечески — сколько штук, по какой ставке и что она вместо полной
    assert "- 9 шт. × 100 ₽ = 900 ₽" in msg
    assert "Налог на лень: 9 шт. оплачиваются по пониженной ставке 100 ₽ вместо 120 ₽." in msg
    assert "С учётом налога на лень" in msg
    assert "Остальные" not in msg and "Оплачено штук" not in msg
    assert "ИТОГО К ВЫПЛАТЕ: 900 ₽" in msg


def test_lazy_history_reasons(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)  # выдача не внесена
    did_issued(conn, ivan, WEEK[1], 15)
    hist = {h["shift_date"]: h for h in payouts.lazy_history(conn, ivan["id"], 20)}
    assert hist[WEEK[0].isoformat()]["accrued"] is False and hist[WEEK[0].isoformat()]["issued"] is None
    h = hist[WEEK[1].isoformat()]
    assert h["accrued"] is True and h["team_plan"] == 20 and h["fact"] == 15 and h["plan"] == 20
