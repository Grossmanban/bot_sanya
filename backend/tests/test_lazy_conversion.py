"""25.12 (ТЗ «Пешеходы» №7, §23 п. 5): конвертация копилки налога на лень в штрафные единицы — отдельная
операция с предпросмотром и подтверждением, никогда не автоматическая. штрафные единицы =
пол(единицы × (ставка − ставка лени) ÷ личная ставка), дробный остаток остаётся в копилке целыми штуками.
Списанные единицы уходят из копилки таблицей lazy_writes — двойного учёта нет: при выплате они больше не
оплачиваются по ставке лени, а конвертация НЕ откатывается при правке/аннулировании выплаты."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_settings, finance, payouts
from app import services as svc
from app.api import create_app
from app.timeutil import today_local

from .conftest import requisites
from .test_api import headers, key
from .test_features import FakeNotifier
from .test_rates import did_issued
from .test_violations import person


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, FakeNotifier(conn)))


def oh():
    return headers(999, "Саня", "Владелец", "boss")


def pool_of(conn, u, pieces):
    """Копилка из «ленивых» дней назад от сегодня (до границы v2 — старое правило: все штуки дня)."""
    today = today_local()
    for i in range(pieces // 10):
        did_issued(conn, u, today - timedelta(days=i + 1), 10)
    if pieces % 10:
        did_issued(conn, u, today - timedelta(days=pieces // 10 + 1), pieces % 10)


def test_preview_math_and_no_side_effects(conn, make_user):
    """Предпросмотр: 60 × (120 − 100) ÷ 120 = 10 штрафных единиц — и ничего не списано, ничего не создано."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Иван")
    pool_of(conn, u, 60)
    p = payouts.lazy_convert_preview(conn, owner, u["id"])
    assert (p["units"], p["rate_base"], p["rate_lazy"], p["unit_rate"]) == (60, 120, 100, 120)
    assert (p["fine_units"], p["written_units"], p["remainder_units"]) == (10, 60, 0)
    assert p["rub_equivalent"] == 1200 and "60" in p["formula"] and "= 10" in p["formula"]
    assert payouts.lazy_pool(conn, u["id"], 20, today_local()) == 60  # копилка цела
    assert conn.execute("SELECT COUNT(*) FROM lazy_writes").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0] == 0


def test_convert_writes_fine_and_writes_off(conn, make_user):
    """Конвертация: штрафные единицы по замороженной ставке (source lazy_conversion), списание из копилки,
    журнал LAZY_CONVERTED. Копилка обнулена — при выплате эти штуки больше не оплачиваются по ставке лени."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Иван")
    pool_of(conn, u, 60)
    res = payouts.lazy_convert(conn, owner, u["id"], svc.new_key())
    assert (res["fine_units"], res["pool_units"], res["remainder_units"]) == (10, 60, 0)
    tx = finance.get(conn, res["tx_id"])
    assert (tx["type"], tx["pieces"], tx["rate"], tx["amount"], tx["status"]) == ("fine", 10, 120, 1200, "active")
    assert tx["source"] == "lazy_conversion"
    write = conn.execute("SELECT * FROM lazy_writes WHERE user_id = ?", (u["id"],)).fetchone()
    assert (write["units"], write["kind"], write["conversion_id"]) == (60, "lazy_conversion", res["id"])
    row = conn.execute("SELECT * FROM lazy_conversions WHERE id = ?", (res["id"],)).fetchone()
    assert (row["user_id"], row["rate_base"], row["rate_lazy"], row["unit_rate"], row["created_by"]) == \
        (u["id"], 120, 100, 120, "999")
    ev = conn.execute("SELECT * FROM event_logs WHERE event_type = 'LAZY_CONVERTED'").fetchone()
    assert ev["user_id"] == u["id"] and ev["idempotency_key"]
    assert payouts.lazy_pool(conn, u["id"], 20, today_local()) == 0
    # сотрудник видит штрафные единицы без рублей
    summary = finance.employee_summary(conn, u["id"])
    assert summary["fine_units"] == 10 and summary["old_fines"] == 0


def test_http_rights_and_notification(conn, make_user):
    """Маршруты: сотруднику и админу без права денег — 403; владельцу — 200. Сотруднику уходит уведомление
    в штуках, без рублей (как у других штрафов)."""
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    u = person(conn, make_user, "Иван")
    pool_of(conn, u, 60)
    mine = headers(u["telegram_id"], "Иван", "Тестов", "ivan")
    assert client.post("/api/admin/lazy-pool/convert/preview", json={"user_id": u["id"]}, headers=mine).status_code == 403
    assert client.post("/api/admin/lazy-pool/convert", json={"user_id": u["id"], "idempotency_key": key()},
                       headers=mine).status_code == 403
    admin = person(conn, make_user, "Аркадий", role="admin")
    ah = headers(admin["telegram_id"], "Аркадий", "Тестов", "arkady")
    assert client.post("/api/admin/lazy-pool/convert/preview", json={"user_id": u["id"]}, headers=ah).status_code == 403
    r = client.post("/api/admin/lazy-pool/convert/preview", json={"user_id": u["id"]}, headers=oh())
    assert r.status_code == 200 and r.json()["fine_units"] == 10
    r = client.post("/api/admin/lazy-pool/convert", json={"user_id": u["id"], "idempotency_key": key()}, headers=oh())
    assert r.status_code == 200 and r.json()["conversion"]["fine_units"] == 10
    client.get("/healthz")  # фоновые отправки завершаются
    mine_sent = [t for cid, t in n.sent if cid == u["telegram_id"]]
    assert any("конвертирована" in t and "10 штрафн" in t for t in mine_sent)
    assert all("₽" not in t for t in mine_sent)  # только штуки
    h = client.get("/api/admin/lazy-conversions", params={"user_id": u["id"]}, headers=oh()).json()["items"]
    assert len(h) == 1 and h[0]["fine_units"] == 10


def test_idempotent_and_empty_pool(conn, make_user):
    """Повтор с тем же ключом не двоит; пустая копилка — 409."""
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Иван")
    k = key()
    r = client.post("/api/admin/lazy-pool/convert", json={"user_id": u["id"], "idempotency_key": k}, headers=oh())
    assert r.status_code == 409  # копилка пуста
    assert r.json()["code"] == "empty_pool"
    pool_of(conn, u, 60)
    first = client.post("/api/admin/lazy-pool/convert", json={"user_id": u["id"], "idempotency_key": k}, headers=oh())
    again = client.post("/api/admin/lazy-pool/convert", json={"user_id": u["id"], "idempotency_key": k}, headers=oh())
    assert first.status_code == 200 and again.status_code == 200
    assert again.json()["conversion"]["id"] == first.json()["conversion"]["id"]
    assert conn.execute("SELECT COUNT(*) FROM lazy_conversions").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM lazy_writes").fetchone()[0] == 1


def test_remainder_stays_in_the_pool(conn, make_user):
    """Дробный остаток остаётся в копилке целыми штуками: 7 × 20 ÷ 120 = 1 штрафная единица, 6 штук списаны,
    1 ждёт в копилке; конвертировать её одну раньше времени нельзя."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Иван")
    pool_of(conn, u, 7)
    res = payouts.lazy_convert(conn, owner, u["id"], svc.new_key())
    assert (res["fine_units"], res["written_units"], res["remainder_units"]) == (1, 6, 1)
    assert payouts.lazy_pool(conn, u["id"], 20, today_local()) == 1
    with pytest.raises(svc.ServiceError) as e:
        payouts.lazy_convert(conn, owner, u["id"], svc.new_key())
    assert e.value.code == "nothing_to_convert"
    assert payouts.lazy_pool(conn, u["id"], 20, today_local()) == 1


def test_no_double_counting_and_no_revert_on_annul(conn, make_user):
    """Списанные единицы при выплате не облагаются (нет двойного учёта); аннулирование выплаты возвращает
    штраф активным, но конвертацию не откатывает — списание из копилки остаётся."""
    from .test_payouts_manual import world

    owner, north, vera, ivan, petya = world(conn, make_user)
    pool_of(conn, ivan, 60)
    payouts.lazy_convert(conn, owner, ivan["id"], svc.new_key())
    assert payouts.lazy_pool(conn, ivan["id"], 20, today_local()) == 0
    requisites(conn, ivan)
    batch = payouts.commit(conn, owner, "Зарплата", today_local() - timedelta(days=30), today_local(),
                           payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 1200}], [], [], svc.new_key())
    item = next(i for i in batch["items"] if i["user_id"] == ivan["id"])
    assert item["lazy_units"] == 0 and item["pieces_pay"] == 1200  # копилка пуста — налог не применяется
    assert item["fines"] == 1200 and item["total"] == 0            # штраф-конвертация погашен выплатой
    payouts.annul(conn, owner, batch["id"], "Ошибка", False, svc.new_key())
    fine = conn.execute("SELECT * FROM financial_transactions WHERE source = 'lazy_conversion'").fetchone()
    assert fine["status"] == "active"  # штраф вернулся активным — его погасит следующая выплата
    assert payouts.lazy_pool(conn, ivan["id"], 20, today_local()) == 0  # конвертация НЕ откатилась
    conv = conn.execute("SELECT * FROM lazy_conversions").fetchone()
    assert conv["pool_units"] == 60 and conv["fine_units"] == 10


def test_account_delete_wipes_tables(conn, make_user):
    """Удаление аккаунта уносит конвертации и списания человека (связанные проводки — тоже)."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Иван")
    pool_of(conn, u, 60)
    payouts.lazy_convert(conn, owner, u["id"], svc.new_key())
    assert conn.execute("SELECT COUNT(*) FROM lazy_conversions WHERE user_id = ?", (u["id"],)).fetchone()[0] == 1
    svc.delete_account(conn, owner, u["id"], svc.new_key())
    assert conn.execute("SELECT COUNT(*) FROM lazy_conversions WHERE user_id = ?", (u["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM lazy_writes WHERE user_id = ?", (u["id"],)).fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
