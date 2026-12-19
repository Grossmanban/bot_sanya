"""19.12 (просьба владельца): несгораемые LP следуют за ступенью статуса. Повышение добавляет недостающий
защищённый минимум (BROKE→GRINDER +200), понижение снимает разницу (GRINDER→BROKE −200), бонусные LP сохраняются.
Системная строка журнала «Защищённый минимум статуса» не аннулируется как обычная операция."""

import pytest

from app import app_settings, ladder, lp
from app import services as svc

from .test_api import key


def setup(conn):
    app_settings.update(conn, {"ladder_enabled": True})
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


def test_promotion_grants_protected_floor_and_preserves_bonus(conn, make_user):
    owner = setup(conn)
    u = make_user()                                              # BROKE, lp_total 0
    ladder.manual_lp(conn, owner, u["id"], 50, None, key())      # бонус 50 при BROKE (защищённых 0)
    u = svc.get_user(conn, u["id"])
    assert u["ladder_status"] == "BROKE" and u["lp_total"] == 50
    ladder.manual_status(conn, owner, u["id"], "GRINDER", "повышение", key())
    u = svc.get_user(conn, u["id"])
    assert u["lp_total"] == 250                                  # 200 несгораемых + 50 бонус
    assert ladder.protected_of(u) == 200 and ladder.bonus_of(u) == 50


def test_demotion_lowers_protected_and_preserves_bonus(conn, make_user):
    owner = setup(conn)
    u = make_user()
    ladder.manual_lp(conn, owner, u["id"], 250, None, key())     # BROKE: бонус 250
    ladder.manual_status(conn, owner, u["id"], "GRINDER", None, key())
    u = svc.get_user(conn, u["id"])
    assert u["lp_total"] == 450 and ladder.bonus_of(u) == 250    # 200 + 250
    ladder.manual_status(conn, owner, u["id"], "BROKE", "понижение", key())
    u = svc.get_user(conn, u["id"])
    assert u["lp_total"] == 250                                  # несгораемые 0, бонус 250 сохранён
    assert ladder.protected_of(u) == 0 and ladder.bonus_of(u) == 250


def test_floor_line_not_annullable(conn, make_user):
    owner = setup(conn)
    u = make_user()
    ladder.manual_status(conn, owner, u["id"], "GRINDER", None, key())   # +200 защищённого минимума
    tx = conn.execute(
        "SELECT * FROM lp_transactions WHERE user_id = ? AND category = 'Защищённый минимум статуса'",
        (u["id"],)).fetchone()
    assert tx is not None and tx["delta"] == 200
    with pytest.raises(svc.ServiceError) as e:
        lp.annul(conn, owner, tx["id"], None, key())
    assert e.value.code == "system_tx"


def test_recommendation_promotion_syncs_floor(conn, make_user):
    owner = setup(conn)
    u = make_user()
    ladder.manual_lp(conn, owner, u["id"], 250, None, key())     # MIN_TOTAL GRINDER = 250
    u = svc.get_user(conn, u["id"])
    rid = conn.execute(
        "INSERT INTO ladder_recommendations (user_id, kind, target_status, weeks, lp_at_creation, created_at) "
        "VALUES (?, 'promote', 'GRINDER', '[]', ?, 't')", (u["id"], u["lp_total"])).lastrowid
    ladder.decide_recommendation(conn, owner, rid, True, None, None, key())
    u = svc.get_user(conn, u["id"])
    assert u["ladder_status"] == "GRINDER"
    assert u["lp_total"] == 450 and ladder.bonus_of(u) == 250    # бонус 250 сохранён, несгораемые 200