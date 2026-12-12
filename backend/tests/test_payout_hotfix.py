"""12.12, хотфикс мастера выплат: «Не учитывать в выплатах» (тумблер в «Команде», себе — можно),
авто-галочка тренера/инструктора с работавшей командой (team_active), стажёру налог на лень не начисляется
(закрылась стажировка — сразу работает), миграция payout_exempt."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import finance, payouts, recruiting, services as svc
from app.api import create_app
from app.notify import Notifier
from app.timeutil import now_local

from .conftest import requisites
from .test_api import headers, key
from .test_payouts_manual import rows_of, world
from .test_rates import WEEK, did, did_issued
from .test_recruiting import FORM, invited
from .test_violations import person


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


def owner_h(client):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    return h


def preview(client, h, d_from=WEEK[0], d_to=WEEK[-1], **kw):
    body = {"date_from": d_from.isoformat(), "date_to": d_to.isoformat(), "manual": True,
            "amounts": {}, "included": [], "show_blocked": True, **kw}
    r = client.post("/api/admin/payouts/preview", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["rows"]


def intern(conn, make_user, owner, tg=8001):
    """Настоящий стажёр: реферальная ссылка → анкета → обучение → стажировка."""
    friend = make_user(first="Аня")
    trainer = make_user(first="Тренер")
    invited(conn, friend, tg)
    user, app = recruiting.submit(conn, {"id": tg, "username": "stazh"}, {**FORM, "full_name": "Стажёров Стажёр"})
    app, _ = recruiting.assign_training(conn, owner, app["id"], now_local().date() + timedelta(days=1), "11:00",
                                        "Европа", trainer["id"], svc.new_key())
    app, _ = recruiting.start_internship(conn, owner, app["id"], svc.new_key())
    trainee = svc.get_user(conn, user["id"])
    requisites(conn, trainee)
    return trainee, app


# ---------------------------------------------------------------- тумблер «Не учитывать в выплатах»


def test_payout_exempt_hides_person(client, conn, make_user):
    oh = owner_h(client)
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 25)
    did_issued(conn, petya, WEEK[1], 25)
    finance.record(conn, user_id=ivan["id"], type="fine", amount=300, reason="Штраф", actor_tg=999)
    assert ivan["id"] in {r["user_id"] for r in preview(client, oh)}
    r = client.post(f"/api/admin/team/{ivan['id']}/payout-exempt", json={"on": True, "idempotency_key": key()},
                    headers=oh)
    assert r.status_code == 200 and r.json()["user"]["payout_exempt"] is True
    rows = preview(client, oh)
    assert ivan["id"] not in {r["user_id"] for r in rows}  # даже с show_blocked
    assert {vera["id"], petya["id"]} <= {r["user_id"] for r in rows}
    # включить исключённого в фиксацию нельзя даже через API — 422; без него выплата проходит, долг остаётся
    with pytest.raises(svc.ServiceError) as exc:
        payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                       [{"user_id": ivan["id"], "amount": 1200}, {"user_id": petya["id"], "amount": 1200}],
                       [], [], svc.new_key())
    assert exc.value.code == "amount_required"
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": petya["id"], "amount": 1200}], [], [], svc.new_key())
    assert ivan["id"] not in {i["user_id"] for i in batch["items"]}
    assert finance.balance(conn, ivan["id"])["fines"] == 300
    assert conn.execute("SELECT 1 FROM event_logs WHERE event_type = 'PAYOUT_EXEMPT_SET'").fetchone()
    # выключение — человек снова в мастере
    r = client.post(f"/api/admin/team/{ivan['id']}/payout-exempt", json={"on": False, "idempotency_key": key()},
                    headers=oh)
    assert r.status_code == 200 and r.json()["user"]["payout_exempt"] is False
    assert ivan["id"] in {r["user_id"] for r in preview(client, oh)}


def test_payout_exempt_self_and_permissions(client, conn, make_user):
    oh = owner_h(client)
    owner, north, vera, ivan, petya = world(conn, make_user)
    # себе — можно: владелец убирает себя из выплат сам
    r = client.post(f"/api/admin/team/{owner['id']}/payout-exempt", json={"on": True, "idempotency_key": key()},
                    headers=oh)
    assert r.status_code == 200 and r.json()["user"]["payout_exempt"] is True
    assert owner["id"] not in {r["user_id"] for r in preview(client, oh)}
    # посторонний сотрудник не может убрать другого
    r = client.post(f"/api/admin/team/{ivan['id']}/payout-exempt", json={"on": True, "idempotency_key": key()},
                    headers=headers(petya["telegram_id"]))
    assert r.status_code == 403
    # тренер своей сети — может (право work_status над своими)
    r = client.post(f"/api/admin/team/{ivan['id']}/payout-exempt", json={"on": True, "idempotency_key": key()},
                    headers=headers(vera["telegram_id"]))
    assert r.status_code == 200


# ---------------------------------------------------------------- авто-галочка тренера/инструктора


def test_team_active_when_team_worked(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 25)  # команда работала, тренер сам — нет
    rows = rows_of(conn, WEEK[0], WEEK[-1], {}, set())
    assert rows[vera["id"]]["team_active"] is True
    assert rows[ivan["id"]]["team_active"] is False
    # инструктор со своими людьми — тоже
    ins = person(conn, make_user, "Инна", network=north["id"], role="instructor")
    conn.execute("UPDATE users SET instructor_id = ? WHERE id = ?", (ins["id"], petya["id"]))
    did_issued(conn, petya, WEEK[1], 25)
    rows = rows_of(conn, WEEK[0], WEEK[-1], {}, set())
    assert rows[ins["id"]]["team_active"] is True
    # период без работы команды — галочка не сама
    rows = rows_of(conn, WEEK[-1] + timedelta(days=30), WEEK[-1] + timedelta(days=36), {}, set())
    assert rows[vera["id"]]["team_active"] is False


# ---------------------------------------------------------------- стажёр и налог на лень


def test_intern_has_no_lazy_tax_until_done(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    trainee, app = intern(conn, make_user, owner)
    day = WEEK[0]
    did_issued(conn, trainee, day, 10)  # ленивый день: копилка 10 штук
    assert payouts.lazy_pool(conn, trainee["id"], 20, WEEK[-1]) == 10
    rows = rows_of(conn, WEEK[0], WEEK[-1], {trainee["id"]: 1200}, {trainee["id"]})
    r = rows[trainee["id"]]
    assert r["entered_units"] == 10
    assert r["lazy_units"] == 0 and r["pieces_pay"] == 1200  # вся сумма по полной ставке
    assert r["lazy_before"] == 10 and r["lazy_after"] == 10  # копилка не тронута
    assert r["internship"]["take"] == 10  # первые штуки — в стажировку
    # стажировка закрылась — налог на лень сразу работает
    recruiting.confirm_stage(conn, owner, app["id"], 1, 20, 0, svc.new_key())
    assert not recruiting.is_trainee(svc.get_user(conn, trainee["id"]))
    rows = rows_of(conn, WEEK[0], WEEK[-1], {trainee["id"]: 1200}, {trainee["id"]})
    r = rows[trainee["id"]]
    assert r["lazy_units"] == 10 and r["pieces_pay"] == 1000
    assert r["internship"] is None


def test_intern_units_feed_trainer_without_lazy(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    trainee, app = intern(conn, make_user, owner)
    conn.execute("UPDATE users SET network_id = ? WHERE id = ?", (north["id"], trainee["id"]))
    did_issued(conn, trainee, WEEK[0], 10)  # копилка 10
    # 1200 ₽ → 10 штук; у стажёра налог не режет штуки — в зачёт тренеру все 10
    rows = rows_of(conn, WEEK[0], WEEK[-1], {trainee["id"]: 1200}, {trainee["id"], vera["id"]})
    assert rows[vera["id"]]["team_volume"] == 10 and rows[vera["id"]]["commission"] == 100
    assert rows[trainee["id"]]["lazy_units"] == 0


# ---------------------------------------------------------------- миграция


def test_migration_payout_exempt(monkeypatch):
    from app import db

    full = list(db.MIGRATIONS)
    idx = full.index(db._payout_exempt)
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx])
    c = db.connect(":memory:")
    user, _ = svc.create_registration(c, 777, "old", "Иван", "Петров")
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx + 1])
    db.migrate(c)
    assert c.execute("SELECT payout_exempt FROM users WHERE id = ?", (user["id"],)).fetchone()[0] == 0
    c.close()


# ---------------------------------------------------------------- 12.12: одно округление вниз + расчёт владельцу


def test_trainer_pieces_floor_once(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    finance.record(conn, user_id=ivan["id"], type="fine", amount=25, reason="Штраф", actor_tg=999)
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1000}, {ivan["id"], vera["id"]})
    # (1000 − 25) ÷ 120 = 8.125 → 8 шт одним округлением вниз (не 10 − ceil(25/120) = 7)
    assert rows[vera["id"]]["team_volume"] == 8 and rows[vera["id"]]["commission"] == 80
    # без долгов — просто сумма ÷ ставка вниз
    rows = rows_of(conn, WEEK[0], WEEK[-1], {petya["id"]: 1250}, {petya["id"], vera["id"]})
    assert rows[vera["id"]]["team_volume"] == 10  # 1250 ÷ 120 = 10.4 → 10


def test_fact_correction_floor_once(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)
    finance.record(conn, user_id=ivan["id"], type="fine", amount=25, reason="Штраф", actor_tg=999)
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 1000}], [], [], svc.new_key())
    # факт приводится к оплаченным штукам: (1000 − 25) ÷ 120 = 8 (не 7)
    assert conn.execute("SELECT fact_volume FROM shifts WHERE user_id = ?", (ivan["id"],)).fetchone()[0] == 8


def test_payout_math_to_owner_and_archive(conn, make_user):
    import asyncio

    from app.notify import Notifier

    from .test_tz2810_access import Recorder

    class Capture(Notifier):
        def __init__(self, conn):
            super().__init__(Recorder(), conn)
            self.archived = []

        async def send_document(self, chat_id, data, filename, caption=None):
            return True

        async def archive(self, tags, text, person=None, photo=None):
            self.archived.append((tags, text))
            return await super().archive(tags, text, person, photo)

    owner, north, vera, ivan, petya = world(conn, make_user)
    finance.record(conn, user_id=ivan["id"], type="fine", amount=25, reason="Штраф", actor_tg=999)
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 1000}], [], [], svc.new_key())
    n = Capture(conn)
    asyncio.run(n.payout_committed(batch, owner))
    to_owner = [t for chat, t in n.bot.sent if chat == 999]
    math = [t for t in to_owner if "РАСЧЁТ ВЫПЛАТЫ" in t]
    assert math and "Период 12.10–18.10" in math[0]
    assert "Вписано 1000 ₽ ÷ ставка 120 ₽" in math[0]
    assert "Штрафы: −25 ₽" in math[0]
    assert "В зачёт тренеру: 8 шт." in math[0]
    assert any(tags == ["выплата", "расчёт"] for tags, _ in n.archived)
    assert conn.execute("SELECT 1 FROM archive_log WHERE tags = 'выплата,расчёт'").fetchone()
