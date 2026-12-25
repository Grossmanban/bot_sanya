"""25.12 (ТЗ «Пешеходы» №13): история выплат сотрудника (/api/me/payouts) и карточка выплаты
(/api/me/payouts/{id}) — разбивка без рублей штрафов (ТЗ 27.10 §19), % качества по неделям периода,
суммы «заработано / выплачено / к выплате». Старые выплаты — строго по сохранённым значениям (§23 п. 17),
аннулированные версии (voided) не показываются, чужие выплаты — 404."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import analytics, finance, payouts
from app import services as svc
from app.api import create_app

from .conftest import requisites
from .test_api import headers, key
from .test_features import FakeNotifier
from .test_payouts_manual import world
from .test_rates import did, did_issued, WEEK


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, FakeNotifier(conn)))


def ih(u):
    return headers(u["telegram_id"], "Иван", "Тестов", "ivan")


def pay(conn, owner, north, u, d_from, d_to, amount):
    requisites(conn, u)
    batch = payouts.commit(conn, owner, "Зарплата", d_from, d_to, payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": u["id"], "amount": amount}], [], [], svc.new_key())
    return next(i for i in batch["items"] if i["user_id"] == u["id"])


def test_history_and_totals(conn, client, make_user):
    """История: период, выполненные и принятые штуки, начислено, итого; суммы «заработано / выплачено /
    к выплате» — начислено и выплачено по прошедшим выплатам, «к выплате» — штуки по принятым отчётам."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    h = ih(ivan)
    empty = client.get("/api/me/payouts", headers=h).json()
    assert empty["items"] == [] and empty["totals"]["earned"] == 0 and empty["totals"]["paid"] == 0
    did(conn, ivan, WEEK[0], 25, plan=25)
    assert client.get("/api/me/payouts", headers=h).json()["totals"]["to_pay_pieces"] == 25  # ещё не выплачено
    item = pay(conn, owner, north, ivan, WEEK[0], WEEK[1], 3000)
    data = client.get("/api/me/payouts", headers=h).json()
    assert len(data["items"]) == 1
    it = data["items"][0]
    assert it["id"] == item["id"] and it["title"] == "Зарплата"
    assert (it["period_from"], it["period_to"]) == (WEEK[0].isoformat(), WEEK[1].isoformat())
    assert (it["personal_volume"], it["accepted_units"]) == (25, 25)   # выполнено и принято к оплате
    assert it["earned"] == 3000 and it["total"] == 3000 and it["bonuses"] == 0
    assert (it["rate_base"], it["rate_lazy"]) == (120, 100)
    assert it["fine_units"] == 0 and it["lazy_units"] == 0
    t = data["totals"]
    assert (t["earned"], t["paid"], t["to_pay_pieces"]) == (3000, 3000, 0)


def test_quality_is_weeks_average(conn, client, make_user):
    """% качества за период — среднее оценок недель, пересекающих период; без оценок — None."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 25, plan=25)
    pay(conn, owner, north, ivan, WEEK[0], WEEK[6] + timedelta(days=2), 3000)  # период в две недели
    it = client.get("/api/me/payouts", headers=ih(ivan)).json()["items"][0]
    assert it["quality_pct"] is None
    analytics.set_quality(conn, owner, ivan["id"], WEEK[0], 90, None, key())
    analytics.set_quality(conn, owner, ivan["id"], WEEK[6] + timedelta(days=1), 80, None, key())
    it = client.get("/api/me/payouts", headers=ih(ivan)).json()["items"][0]
    assert it["quality_pct"] == 85  # недели 12.10 и 19.10 — обе пересекают период


def test_fines_in_units_only_and_deductions_in_rubles(conn, client, make_user):
    """Штрафы сотруднику — только единицы (рублёвого поля штрафа в ответе нет); вычеты и бонусы — рубли."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 25, plan=25)
    finance.create(conn, owner, ivan["id"], "fine", None, "Опоздание", key(), units=3)      # 360 ₽
    finance.create(conn, owner, ivan["id"], "bonus", 500, "Премия", key())
    finance.create(conn, owner, ivan["id"], "deduction", 500, "Форма", key())
    item = pay(conn, owner, north, ivan, WEEK[0], WEEK[1], 3000)
    it = client.get("/api/me/payouts", headers=ih(ivan)).json()["items"][0]
    assert it["fine_units"] == 3                       # единицы вместо рублей
    assert "fines" not in it and "fines_rub" not in it  # рублей штрафа сотруднику нет
    assert it["bonuses"] == 500 and it["deductions"] == 500
    # сначала вычеты, потом штрафы (settle): 3000 + 500 бонус − 500 вычет − 360 штраф = 2640
    assert it["earned"] == 3500 and it["total"] == 2640
    assert it["id"] == item["id"]


def test_lazy_tax_in_units_and_card(conn, client, make_user):
    """Налог на лень в штуках; карточка выплаты — та же разбивка плюс ставки и формула («ленивые» и обычные
    штуки отдельно). Чужая выплата — 404."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did_issued(conn, ivan, WEEK[0], 10)  # ленивый день (10 < 20): 10 единиц копилки
    did(conn, ivan, WEEK[1], 25, plan=25)
    item = pay(conn, owner, north, ivan, WEEK[0], WEEK[1], 4200)  # 35 штук: 10 ленивых + 25 полных
    lst = client.get("/api/me/payouts", headers=ih(ivan)).json()["items"]
    assert (lst[0]["lazy_units"], lst[0]["accepted_units"]) == (10, 35)
    card = client.get(f"/api/me/payouts/{item['id']}", headers=ih(ivan)).json()
    assert (card["lazy_units"], card["full_units"]) == (10, 25)
    assert card["pieces_pay"] == 10 * 100 + 25 * 120
    assert "налог на лень" in card["formula"] and "× 100" in card["formula"] and "× 120" in card["formula"]
    # чужая выплата и несуществующая — 404
    assert client.get(f"/api/me/payouts/{item['id']}", headers=ih(petya)).status_code == 404
    assert client.get("/api/me/payouts/999999", headers=ih(ivan)).status_code == 404


def test_annulled_payouts_are_hidden(conn, client, make_user):
    """Аннулированная выплата (все её строки voided) из истории пропадает; остатки «к выплате» возвращаются."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 25, plan=25)
    item = pay(conn, owner, north, ivan, WEEK[0], WEEK[1], 3000)
    assert len(client.get("/api/me/payouts", headers=ih(ivan)).json()["items"]) == 1
    payouts.annul(conn, owner, item["batch_id"], "Ошибка", False, svc.new_key())
    data = client.get("/api/me/payouts", headers=ih(ivan)).json()
    assert data["items"] == [] and data["totals"]["paid"] == 0
    assert data["totals"]["to_pay_pieces"] == 25  # штуки снова к выплате
