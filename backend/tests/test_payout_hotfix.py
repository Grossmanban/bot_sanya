"""12.12, хотфикс мастера выплат: «Не учитывать в выплатах» (тумблер в «Команде», себе — можно),
авто-галочка тренера/инструктора с работавшей командой (team_active), стажёру налог на лень не начисляется
(закрылась стажировка — сразу работает), миграция payout_exempt; штуки в зачёт и оплаченное — одно округление
вниз; «Расчёт выплаты» — только в архив (12.12 вечером: в личку владельцу не уходит); стажёры — прогресс
по оплаченному, без комиссии и уведомления; редактируемое сообщение сотруднику (предпросмотр + шаблон;
16.12, ТЗ владельца: единый формат персональных отчётов — сам формат проверяет `test_payout_report.py`,
здесь — предпросмотр, подстановки и ставка команды по сохранённой выплате); копилка налога на лень — на сегодня
(ленивый день после конца периода берётся ближайшей выплатой); три показателя в строке мастера."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import finance, networks, payouts, recruiting, services as svc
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


def test_intern_pieces_do_not_feed_trainer(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    trainee, app = intern(conn, make_user, owner)
    conn.execute("UPDATE users SET network_id = ? WHERE id = ?", (north["id"], trainee["id"]))
    did_issued(conn, trainee, WEEK[0], 10)  # копилка 10
    # 1200 ₽ → 10 штук стажёра: налог не режет, но все 10 уходят в стажировку — тренеру 0
    rows = rows_of(conn, WEEK[0], WEEK[-1], {trainee["id"]: 1200}, {trainee["id"], vera["id"]})
    assert rows[vera["id"]]["team_volume"] == 0 and rows[vera["id"]]["commission"] == 0
    assert rows[trainee["id"]]["lazy_units"] == 0
    assert rows[trainee["id"]]["internship"]["take"] == 10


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


def test_paid_pieces_floor_once(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)
    finance.record(conn, user_id=ivan["id"], type="fine", amount=25, reason="Штраф", actor_tg=999)
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 1000}], [], [], svc.new_key())
    # оплаченное = (1000 − 25) ÷ 120 = 8 (не 7); сделанное остаётся 10
    row = conn.execute("SELECT fact_volume, paid_volume FROM shifts WHERE user_id = ?", (ivan["id"],)).fetchone()
    assert row["fact_volume"] == 10 and row["paid_volume"] == 8


def test_payout_math_only_to_archive(conn, make_user):
    """12.12 (просьба владельца): подробный расчёт — только в архив, в личку владельцу не уходит."""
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
    assert to_owner and all("РАСЧЁТ ВЫПЛАТЫ" not in t for t in to_owner)  # реестр и список для банка остаются
    math = [t for tags, t in n.archived if tags == ["выплата", "расчёт"]]
    assert math and "Период 12.10–18.10" in math[0]
    assert "Вписано 1000 ₽ ÷ ставка 120 ₽" in math[0]
    assert "Штрафы: −25 ₽" in math[0]
    assert "В зачёт тренеру: 8 шт." in math[0]
    assert conn.execute("SELECT 1 FROM archive_log WHERE tags = 'выплата,расчёт'").fetchone()



def test_intern_progress_paid_and_no_notification(conn, make_user):
    import asyncio

    from app import recruiting
    from app.notify import Notifier

    from .test_tz2810_access import Recorder

    class Capture(Notifier):
        def __init__(self, conn):
            super().__init__(Recorder(), conn)

        async def send_document(self, chat_id, data, filename, caption=None):
            return True

    owner, north, vera, ivan, petya = world(conn, make_user)
    trainee, app = intern(conn, make_user, owner)
    conn.execute("UPDATE users SET network_id = ? WHERE id = ?", (north["id"], trainee["id"]))
    did(conn, trainee, WEEK[0], 20)  # по отчёту сделано 20 — но это не оплачено
    conn.execute("UPDATE shifts SET training = 1 WHERE user_id = ?", (trainee["id"],))  # учебная смена стажёра
    p = recruiting.progress(conn, recruiting.get(conn, app["id"]))
    assert p["units"] == 0 and p["fact"] == 20  # стажировка считается оплаченным, не отчётом
    batch = payouts.commit(conn, owner, "Стажёру", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": trainee["id"], "amount": 1800}], [], [], svc.new_key())
    # 1800 ÷ 120 = 15 оплачено — стажировка сама стала 15 из 20
    p = recruiting.progress(conn, recruiting.get(conn, app["id"]))
    assert p["units"] == 15 and p["paid"] == 15 and p["target"] == 20
    n = Capture(conn)
    asyncio.run(n.payout_committed(batch, owner))
    assert all(chat != trainee["telegram_id"] for chat, _ in n.bot.sent)  # стажёру уведомления нет
    assert all("РАСЧЁТ ВЫПЛАТЫ" not in t for _, t in n.bot.sent)  # 12.12: расчёт — только в архив
    assert conn.execute("SELECT 1 FROM archive_log WHERE tags = 'выплата,расчёт'").fetchone()


# ---------------------------------------------------------------- 12.12 (просьба голосом): копилка на сегодня, понятные сообщения


def test_lazy_day_after_the_period_is_taken_by_the_nearest_payout(conn, make_user):
    """Смирнов Кирилл: выплата за прошлую неделю, а ленивый день — после её конца. Копилка считалась на конец
    периода, налог не выходил; теперь выплата берёт копилку на сегодня, какой бы период она ни закрывала."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 9)  # ленивый день в периоде: копилка 9
    did_issued(conn, ivan, WEEK[-1] + timedelta(days=5), 15, plan=35)  # после конца периода: всего 24
    rows = rows_of(conn, WEEK[0], WEEK[-1], {ivan["id"]: 1200}, {ivan["id"]})
    r = rows[ivan["id"]]
    # 1200 ₽ → 10 шт.; копилка на сегодня 24, а не 9 на конец периода, — все 10 по ставке лени
    assert (r["lazy_before"], r["lazy_units"], r["full_units"]) == (24, 10, 0)
    assert r["pieces_pay"] == 1000 and r["total"] == 1000
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 1200}], [], [], svc.new_key())
    item = next(i for i in batch["items"] if i["user_id"] == ivan["id"])
    assert (item["lazy_units"], item["lazy_before"], item["total"]) == (10, 24, 1000)
    # списано 10, осталось 14 — их возьмёт следующая выплата
    assert payouts.lazy_pool(conn, ivan["id"], 20, now_local().date()) == 14
    # выпуск за более ранний период тоже берёт накопленное — как штрафы и вычеты: 20 шт., 14 из них ленивые
    rows = rows_of(conn, WEEK[0], WEEK[0], {ivan["id"]: 2400}, {ivan["id"]})
    assert rows[ivan["id"]]["lazy_units"] == 14 and rows[ivan["id"]]["pieces_pay"] == 14 * 100 + 6 * 120


def plain(html: str) -> str:
    """The report as a person reads it: the non-breaking spaces before «₽» and «шт.» are spaces."""
    return html.replace("\xa0", " ")


def test_receipt_is_plain_words(conn, make_user):
    """12.12 (просьба владельца), ТЗ §1: без «Оплачено штук» и «остальные» — начислено, штраф целыми штуками,
    к выплате, расчёт; тренеру — команда в штуках, ставке и сумме."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    finance.create(conn, owner, ivan["id"], "fine", None, "Штраф", key(), units=1)  # 120 ₽ = одна штука
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 4200}, {"user_id": petya["id"], "amount": 4800},
                            {"user_id": vera["id"], "amount": 0}], [], [], key())

    def item(uid):
        return next(i for i in batch["items"] if i["user_id"] == uid)

    # сотрудник: 35 шт. × 120, минус штраф — целая штука
    assert plain(payouts.payout_paid_text(conn, item(ivan["id"]), "12.10–18.10")) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Начислено: 35 шт.\nШтрафы: −1 шт.\nК выплате: 34 шт.\n\nРасчёт:\n34 шт. × 120 ₽ = 4 080 ₽\n\n"
        "━━━━━━━━━━━━━━\nИТОГО К ВЫПЛАТЕ: 4 080 ₽")
    # тренер: 34 штуки Ивана (после штрафа) + 40 Пети по ставке командных 10
    trainer = plain(payouts.payout_paid_text(conn, item(vera["id"]), "12.10–18.10"))
    assert trainer.startswith(
        "<b>📊 ОТЧЁТ ТРЕНЕРА</b>\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Результат команды:\n- Выполнено: 75 шт.\n- Штрафы: −1 шт.\n- Оплачиваемый объём: 74 шт.\n\n"
        "Расчёт командной выплаты:\n74 шт. × 10 ₽ = 740 ₽\n\n"
        "━━━━━━━━━━━━━━\nИТОГО К ВЫПЛАТЕ: 740 ₽")


def test_receipt_shows_the_lazy_tax_and_what_it_costs(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[-1] + timedelta(days=5), 15, plan=35)  # ленивый день после периода: копилка 15
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 11880}], [], [], svc.new_key())  # 99 шт.
    item = next(i for i in batch["items"] if i["user_id"] == ivan["id"])
    assert (item["lazy_units"], item["total"]) == (15, 1500 + 84 * 120)
    assert plain(payouts.payout_paid_text(conn, item, "12.10–18.10")) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\nС учётом налога на лень\n\n📅 Выплата за: 12.10–18.10\n\n"
        "Начислено: 99 шт.\n\nРазбивка по ставкам:\n"
        "- 84 шт. × 120 ₽ = 10 080 ₽\n"
        "- 15 шт. × 100 ₽ = 1 500 ₽\n"
        "Налог на лень: 15 шт. оплачиваются по пониженной ставке 100 ₽ вместо 120 ₽.\n\n"
        "━━━━━━━━━━━━━━\nИТОГО К ВЫПЛАТЕ: 11 580 ₽")


def test_team_rate_is_printed_only_when_it_adds_up(conn, make_user):
    """Ставки в строке выплаты нет — отчёт берёт её из расчёта по тем же правилам. Когда перечитать нельзя
    (настройки поменялись после выплаты), ставка выводится из сохранённых штук и суммы — и не печатается,
    если целой ставки нет."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 1200}, {"user_id": vera["id"], "amount": 0}], [], [], key())
    item = next(i for i in batch["items"] if i["user_id"] == vera["id"])
    text = payouts.payout_paid_text(conn, item, "12.10–18.10")
    assert "10 шт. × 10 ₽ = 100 ₽" in plain(text)
    networks.set_rates(conn, owner, north["id"], {"ladder": [{"from": 1, "rate": 25}]}, key())  # после выплаты
    assert "10 шт. × 10 ₽ = 100 ₽" in plain(payouts.payout_paid_text(conn, item, "12.10–18.10"))  # деньги те же
    conn.execute("UPDATE payout_items SET commission = 103 WHERE id = ?", (item["id"],))
    item = next(i for i in payouts.batch(conn, item["batch_id"])["items"] if i["user_id"] == vera["id"])
    assert "Результат команды:\n- Выполнено: 10 шт.\n\nКомандные: 103 ₽\n" in plain(
        payouts.payout_paid_text(conn, item, "12.10–18.10"))


def test_notice_preview_and_editable_template(client, conn, make_user):
    oh = owner_h(client)
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 25)
    body = {"date_from": WEEK[0].isoformat(), "date_to": WEEK[-1].isoformat(), "manual": True,
            "amounts": {str(ivan["id"]): 1200}, "included": [ivan["id"]]}
    r = client.post("/api/admin/payouts/notice-preview", json=body, headers=oh)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == svc.full_name(ivan)
    assert plain(r.json()["text"]) == (
        "<b>💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА</b>\n\n📅 Выплата за: 12.10–18.10\n\nНачислено: 10 шт.\n\n"
        "Расчёт:\n10 шт. × 120 ₽ = 1 200 ₽\n\n━━━━━━━━━━━━━━\nИТОГО К ВЫПЛАТЕ: 1 200 ₽")
    # правка шаблона — предпросмотр и отправка в новом виде
    r = client.put("/api/admin/texts/payout_paid",
                   json={"text": "Привет! {header}\nВыплата за {period}\n{math}\nК выплате: {total}{debt}{memo}",
                         "idempotency_key": key()}, headers=oh)
    assert r.status_code == 200, r.text
    r2 = client.post("/api/admin/payouts/notice-preview", json=body, headers=oh)
    assert "Привет!" in r2.json()["text"] and "К выплате: 1 200 ₽" in plain(r2.json()["text"])
    # все подстановки обязаны остаться в тексте
    r = client.put("/api/admin/texts/payout_paid",
                   json={"text": "Привет! {period}\n{math}\n{total}{debt}", "idempotency_key": key()}, headers=oh)
    assert r.status_code == 422 and r.json()["code"] == "placeholder_missing"
    assert "{header}" in r.json()["detail"] and "{memo}" in r.json()["detail"]
    # возврат исходного
    r = client.put("/api/admin/texts/payout_paid", json={"text": None, "idempotency_key": key()}, headers=oh)
    assert r.status_code == 200
    r3 = client.post("/api/admin/payouts/notice-preview", json=body, headers=oh)
    assert "💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА" in r3.json()["text"]


def test_rows_show_three_metrics(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 40)  # план 20, сделано 40
    payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                   [{"user_id": ivan["id"], "amount": 2400}], [], [], svc.new_key())  # оплачено 20
    rows = rows_of(conn, WEEK[0], WEEK[-1], {}, set())
    r = rows[ivan["id"]]
    assert r["plan_volume"] == 20 and r["personal_volume"] == 40 and r["paid_volume"] == 20
