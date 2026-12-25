"""25.12 (ТЗ «Пешеходы» №1, §23 п. 1–3): правило v3 — «налог на недобор». Выключатель по умолчанию
выключен — ни один рубль не меняется. Включение фиксирует границу (raw:lazy_rule_v3_since = день включения):
с неё день добавляет в копилку не все штуки, а пол(недобор × кратность), где недобор — от личной цели
(цель = запрос × min(1, выдано команде ÷ план команды)); недобор ≤ допуска (включительно) — налога нет;
командный гейт прежний (выдача ≥ (100 − lazy_day_tolerance)% плана, включительно, ровно 95% — выполнено).
Дни до границы считаются по прежним правилам без изменений; выключение стирает границу."""

from datetime import date, timedelta

import pytest

from app import app_settings, payouts, rates
from app import services as svc

from .conftest import requisites
from .test_lazy_rule import issued
from .test_payout_hotfix import intern
from .test_rates import did
from .test_violations import person


def enable(conn, **over):
    """Включает правило v3 и возвращает его границу — «сегодня» из БД (прогон через полночь не ломает тесты)."""
    app_settings.update(conn, {"lazy_shortfall_tax": True, **over})
    return date.fromisoformat(app_settings.get_raw(conn, "lazy_rule_v3_since"))


def rows_of(conn, d_from, d_to, amounts, included, **common):
    return {r["user_id"]: r for r in payouts.calculate(conn, d_from, d_to, payouts.Rates.from_dict(common or None),
                                                       None, amounts, included)}


def row(conn, user, d_from, d_to, amount, **common):
    return rows_of(conn, d_from, d_to, {user["id"]: amount}, {user["id"]}, **common)[user["id"]]


def commit(conn, owner, user, d_from, d_to, amount):
    requisites(conn, user)
    return payouts.commit(conn, owner, "Зарплата", d_from, d_to, payouts.Rates.from_dict(None), None,
                          [{"user_id": user["id"], "amount": amount}], [], [], svc.new_key())


def test_off_by_default_keeps_v2(conn, make_user):
    """Выключено (по умолчанию): запрос 50, сделано 44 — день копится по v2 всеми 44 штуками, налога v3 нет."""
    u = person(conn, make_user, "Иван")
    did(conn, u, date(2026, 12, 1), 44, plan=50)
    issued(conn, date(2026, 12, 1), 50)
    s = app_settings.get_all(conn)
    assert s["lazy_shortfall_tax"] is False and s["lazy_allowance_pct"] == 10 and s["lazy_tax_multiplier"] == 3
    assert app_settings.get_raw(conn, "lazy_rule_v3_since") is None
    # день до границы v2 (миграция ставит её на день схемы): 2026-12-01 < v2 — старое правило, 44 >= порога 30
    assert payouts.lazy_pool(conn, u["id"], 30, date(2026, 12, 1)) == 0
    today = date.fromisoformat(app_settings.get_raw(conn, "lazy_rule_v2_since"))
    did(conn, u, today, 44, plan=50)
    issued(conn, today, 50)
    assert payouts.lazy_pool(conn, u["id"], 30, today) == 44  # v2: факт ниже запроса — все штуки дня


def test_spec_example_and_history(conn, make_user):
    """Пример ТЗ: запрос 50, факт 44 (12% > 10%) → 6 × 3 = 18 единиц; в истории — цель, недобор, %, формула."""
    TODAY = enable(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 44, plan=50)
    issued(conn, TODAY, 50)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 18
    h = payouts.lazy_history(conn, u["id"], 30)[0]
    assert (h["rule"], h["units"], h["accrued"]) == ("v3", 18, True)
    assert (h["goal"], h["shortfall"], h["shortfall_pct"]) == (50.0, 6.0, 12.0)
    assert (h["allowance"], h["multiplier"]) == (10, 3)
    assert h["gate_ok"] is True and h["issued"] == 50 and h["team_plan"] == 50
    assert h["plan"] == 50 and h["fact"] == 44  # прежние имена истории на месте


def test_exact_allowance_is_free(conn, make_user):
    """Ровно 10% недовыполнения — в допуске (включительно), налога нет; 12% — налог есть."""
    TODAY = enable(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 36, plan=40)  # недобор 4 = ровно 10% цели 40
    issued(conn, TODAY, 40)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 0
    did(conn, u, TODAY + timedelta(days=1), 44, plan=50)  # недобор 6 = 12% — налог
    issued(conn, TODAY + timedelta(days=1), 50)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY + timedelta(days=1)) == 18


def test_team_gate_95_inclusive(conn, make_user):
    """Командный гейт прежний и включительный: выдали ровно 95% плана — день считается, 94% — нет.
    Цель считается по фактически выданному: при 38 из 40 цель = 40 × 0,95 = 38."""
    TODAY = enable(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 44, plan=40)
    issued(conn, TODAY, 38)  # 95% от 40 — включительно; цель 38, факт 44 — недобора нет
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 0
    did(conn, u, TODAY + timedelta(days=1), 30, plan=40)
    issued(conn, TODAY + timedelta(days=1), 37)  # 92,5% — объёма не хватило, день никому не копится
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY + timedelta(days=1)) == 0
    issued(conn, TODAY + timedelta(days=1), 38)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY + timedelta(days=1)) == 24  # цель 38, недобор 8 × 3


def test_issued_correction_does_not_punish_unissued_volume(conn, make_user):
    """Поправка на выданное (после командного гейта): план команды 40, выдали 38 (95%) — цель каждого
    пропорционально выдаче; при выдаче всего плана цель равна запросу."""
    TODAY = enable(conn)
    u1, u2 = person(conn, make_user, "Иван"), person(conn, make_user, "Пётр")
    did(conn, u1, TODAY, 30, plan=30)
    did(conn, u2, TODAY, 5, plan=10)
    issued(conn, TODAY, 38)  # 95% плана команды — гейт пройден
    assert payouts.lazy_pool(conn, u1["id"], 30, TODAY) == 0   # цель 28,5, факт 30 — недобора нет
    assert payouts.lazy_pool(conn, u2["id"], 30, TODAY) == 13  # цель 9,5, недобор 4,5 → пол(4,5 × 3)
    issued(conn, TODAY, 40)  # выдали весь план
    assert payouts.lazy_pool(conn, u1["id"], 30, TODAY) == 0   # цель 30 = запрос, факт 30
    assert payouts.lazy_pool(conn, u2["id"], 30, TODAY) == 15  # цель 10, недобор 5 × 3


def test_multiplier_configurable(conn, make_user):
    """Кратность настраивается (1–100), недобор ≤ допуска не облагается при любой кратности."""
    TODAY = enable(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 44, plan=50)
    issued(conn, TODAY, 50)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 18  # 6 × 3
    app_settings.update(conn, {"lazy_tax_multiplier": 7})
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 42  # 6 × 7
    app_settings.update(conn, {"lazy_tax_multiplier": 1})
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 6
    for bad in (0, 101):
        with pytest.raises(svc.ServiceError):
            app_settings.update(conn, {"lazy_tax_multiplier": bad})
    app_settings.update(conn, {"lazy_tax_multiplier": 100})
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 600
    with pytest.raises(svc.ServiceError):  # допуск — проценты 0..100
        app_settings.update(conn, {"lazy_allowance_pct": 101})


def test_days_before_boundary_unchanged(conn, make_user):
    """Дни до включения считаются по прежним правилам: вчерашний день — по старому правилу 09.12."""
    TODAY = enable(conn)
    YESTERDAY = TODAY - timedelta(days=1)
    u = person(conn, make_user, "Иван")
    did(conn, u, YESTERDAY, 10, plan=20)  # старое правило: факт < порога И запроса — копится факт 10
    issued(conn, YESTERDAY, 20)
    did(conn, u, TODAY, 44, plan=50)      # день v3: 6 × 3 = 18
    issued(conn, TODAY, 50)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 28  # 10 (старый день целиком) + 18 (v3)
    h = {x["shift_date"]: x for x in payouts.lazy_history(conn, u["id"], 30)}
    assert h[YESTERDAY.isoformat()]["rule"] == "old" and h[YESTERDAY.isoformat()]["units"] == 10
    assert h[TODAY.isoformat()]["rule"] == "v3" and h[TODAY.isoformat()]["units"] == 18


def test_toggle_off_restores_old_rules(conn, make_user):
    """Выключение стирает границу — дни возвращаются к прежним правилам (копилка считается заново по
    правилу своего дня; денег это не меняет, пока владелец не включит правило снова)."""
    TODAY = enable(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 44, plan=50)
    issued(conn, TODAY, 50)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 18
    app_settings.update(conn, {"lazy_shortfall_tax": False})
    assert app_settings.get_raw(conn, "lazy_rule_v3_since") is None
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 44  # v2: все штуки дня


def test_exempt_person_has_no_pool(conn, make_user):
    """«Не применять налог на лень» — копилки нет и по правилу v3."""
    TODAY = enable(conn)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Иван")
    rates.set_user_rates(conn, owner, u["id"], {"lazy_exempt": True}, svc.new_key())
    did(conn, u, TODAY, 5, plan=10)
    issued(conn, TODAY, 10)
    assert payouts.lazy_pool(conn, u["id"], 0, TODAY) == 0


def test_intern_pays_without_the_tax(conn, make_user):
    """Стажёру налог на лень не применяется (как и прежде): копилка считается, в выплате не списывается."""
    TODAY = enable(conn)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    trainee, _app = intern(conn, make_user, owner)
    did(conn, trainee, TODAY, 5, plan=10)
    issued(conn, TODAY, 10)
    assert payouts.lazy_pool(conn, trainee["id"], 20, TODAY) == 15  # копилка по правилу v3: 5 × 3
    r = row(conn, trainee, TODAY, TODAY, amount=1200)
    assert r["lazy_units"] == 0 and r["pieces_pay"] == 1200  # в выплате налог не применяется


def test_surplus_carries_over_and_payout_takes_as_before(conn, make_user):
    """Единицы v3 — та же валюта копилки: выплата списывает min(штук, копилка) по ставке лени,
    излишек переносится на следующую выплату и не теряется."""
    TODAY = enable(conn)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 44, plan=50)  # копилка 18
    issued(conn, TODAY, 50)
    nxt = TODAY + timedelta(days=7)
    for d in (nxt, nxt + timedelta(days=1)):
        did(conn, u, d, 25, plan=25)  # хорошая неделя: 50 штук к оплате
        issued(conn, d, 25)
    r = row(conn, u, nxt, nxt + timedelta(days=1), 6000)
    assert (r["lazy_before"], r["lazy_units"], r["full_units"], r["lazy_after"]) == (18, 18, 32, 0)
    assert r["pieces_pay"] == 18 * 100 + 32 * 120  # «сначала налог, потом полная ставка» — как прежде
    commit(conn, owner, u, nxt, nxt + timedelta(days=1), 6000)
    assert payouts.lazy_pool(conn, u["id"], 30, nxt + timedelta(days=1)) == 0  # списано всё
    # излишек переносится: ещё 90 единиц налога (запрос 50, факт 20) при 25 штуках к оплате
    did(conn, u, TODAY + timedelta(days=1), 20, plan=50)
    issued(conn, TODAY + timedelta(days=1), 50)
    did(conn, u, nxt + timedelta(days=2), 25, plan=25)
    issued(conn, nxt + timedelta(days=2), 25)
    r = row(conn, u, nxt + timedelta(days=2), nxt + timedelta(days=2), 3000)  # 25 штук, копилка 18+90−18=90
    assert (r["lazy_before"], r["lazy_units"], r["lazy_after"]) == (90, 25, 65)
    commit(conn, owner, u, nxt + timedelta(days=2), nxt + timedelta(days=2), 3000)
    assert payouts.lazy_pool(conn, u["id"], 30, nxt + timedelta(days=2)) == 65  # излишек не потерялся
