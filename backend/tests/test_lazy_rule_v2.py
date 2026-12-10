"""10.12 (правило владельца v2): с дня выкладки (миграция 73, raw:lazy_rule_v2_since) день копится,
если сделано меньше порога ИЛИ меньше своего запроса, И команде выдали не меньше (100 − допуск)%
плана дня (`lazy_day_tolerance`, по умолчанию 5%). Прошлые дни живут по старому правилу 09.12
(меньше порога И меньше запроса, выдача ≥ плана) — прошлое не переписывается."""

from datetime import date, timedelta

import pytest

from app import app_settings, payouts, rates
from app import services as svc

from .test_lazy_rule import issued
from .test_rates import did
from .test_violations import person


def days(conn):
    """«Сегодня» — прямо из границы правила в БД: прогон через полночь не ломает тесты."""
    v2 = date.fromisoformat(app_settings.get_raw(conn, "lazy_rule_v2_since"))
    return v2, v2 - timedelta(days=1)


def test_small_request_fulfilled_is_taxed_now(conn, make_user):
    """Запросил 10, сделал 10 — раньше день не копился (факт = запрос), теперь копится: факт < порога 30."""
    TODAY, _ = days(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 10, plan=10)
    issued(conn, TODAY, 10)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 10


def test_fact_above_threshold_and_request_is_free(conn, make_user):
    """Запросил 10, сделал 30 — налога нет; запросил 40, сделал 40 — налога нет."""
    TODAY, _ = days(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 30, plan=10)
    issued(conn, TODAY, 30)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 0
    did(conn, u, TODAY + timedelta(days=1), 40, plan=40)
    issued(conn, TODAY + timedelta(days=1), 40)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY + timedelta(days=1)) == 0


def test_below_own_request_above_threshold_is_taxed(conn, make_user):
    """Запросил 40, сделал 35 — факт выше порога, но ниже обещанного: день копится."""
    TODAY, _ = days(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 35, plan=40)
    issued(conn, TODAY, 40)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 35


def test_team_issuance_tolerance_boundary(conn, make_user):
    """План команды 40: выдали 38 (95%) — день копится; выдали 37 — объёма не хватило, не копится."""
    TODAY, _ = days(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 35, plan=40)
    issued(conn, TODAY, 37)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 0
    issued(conn, TODAY, 38)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 35


def test_tolerance_is_configurable(conn, make_user):
    TODAY, _ = days(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 35, plan=40)
    app_settings.update(conn, {"lazy_day_tolerance": 20})
    issued(conn, TODAY, 32)  # 80% — в пределах допуска 20%
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 35
    issued(conn, TODAY, 31)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 0
    with pytest.raises(svc.ServiceError):  # процент — от 0 до 100
        app_settings.update(conn, {"lazy_day_tolerance": 101})


def test_no_issued_volume_day_is_not_counted(conn, make_user):
    TODAY, _ = days(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 10, plan=10)  # выдача не внесена
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 0


def test_old_days_keep_the_old_rule(conn, make_user):
    """Вчерашние дни: факт = малому запросу — не копится (старое правило), факт ниже порога И запроса — копится."""
    TODAY, YESTERDAY = days(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, YESTERDAY, 10, plan=10)
    issued(conn, YESTERDAY, 10)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 0
    did(conn, u, YESTERDAY - timedelta(days=1), 35, plan=40)
    issued(conn, YESTERDAY - timedelta(days=1), 40)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 0  # 35 >= порога 30 — старое правило не копится
    did(conn, u, YESTERDAY - timedelta(days=2), 10, plan=20)
    issued(conn, YESTERDAY - timedelta(days=2), 20)
    assert payouts.lazy_pool(conn, u["id"], 30, TODAY) == 10


def test_exempt_person_has_no_pool(conn, make_user):
    TODAY, _ = days(conn)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Иван")
    rates.set_user_rates(conn, owner, u["id"], {"lazy_exempt": True}, svc.new_key())
    did(conn, u, TODAY, 5, plan=10)
    issued(conn, TODAY, 10)
    assert payouts.lazy_pool(conn, u["id"], 0, TODAY) == 0


def test_history_shows_the_rule_of_its_day(conn, make_user):
    TODAY, YESTERDAY = days(conn)
    u = person(conn, make_user, "Иван")
    did(conn, u, TODAY, 10, plan=10)  # новое правило: факт < порога
    issued(conn, TODAY, 10)
    did(conn, u, YESTERDAY, 10, plan=20)  # старый день: факт < порога И < запроса
    issued(conn, YESTERDAY, 19)  # 95% плана 20 — по старому правилу не хватает (надо ≥ 20)
    hist = {h["shift_date"]: h for h in payouts.lazy_history(conn, u["id"], 30)}
    new = hist[TODAY.isoformat()]
    assert new["accrued"] is True and new["tolerance"] == 5
    old = hist[YESTERDAY.isoformat()]
    assert old["tolerance"] == 0 and old["accrued"] is False
    issued(conn, YESTERDAY, 20)
    hist = {h["shift_date"]: h for h in payouts.lazy_history(conn, u["id"], 30)}
    assert hist[YESTERDAY.isoformat()]["accrued"] is True
