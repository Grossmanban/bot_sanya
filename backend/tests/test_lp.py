"""01.12 LADDER (docs/tz-ladder.md §6–7, §10): LP только вручную; категории/диапазоны/кратность 10; «Прочее»
любое целое; причина обязательна; защищённые несгораемы (списание только бонусных, аннулирование с floor);
пересчёт защищённой части при смене статуса с сохранением бонусных; ручной режим владельца; рекомендации;
журнал и статистика; аннулирование — отдельная запись."""

import pytest

from app import app_settings, ladder, lp
from app import services as svc

from .test_api import key


def setup(conn):
    app_settings.update(conn, {"ladder_enabled": True})
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


def tpl(conn, title, kind="award"):
    return conn.execute("SELECT * FROM lp_templates WHERE title = ? AND kind = ?", (title, kind)).fetchone()["id"]


def test_award_categories_ranges_and_reason(conn, make_user):
    owner = setup(conn)
    u = make_user()
    tid = tpl(conn, "Помощь коллеге")
    tx, changed = lp.op(conn, owner, u["id"], "award", tid, None, 20, "помог коллеге", None, key())
    assert changed and tx["delta"] == 20 and tx["balance_after"] == 20
    assert svc.get_user(conn, u["id"])["lp_total"] == 20
    with pytest.raises(svc.ServiceError) as e:
        lp.op(conn, owner, u["id"], "award", tid, None, 25, "x", None, key())
    assert e.value.code == "bad_amount"                      # не кратно 10
    with pytest.raises(svc.ServiceError) as e:
        lp.op(conn, owner, u["id"], "award", tid, None, 40, "x", None, key())
    assert e.value.code == "bad_amount"                      # выше диапазона
    with pytest.raises(svc.ServiceError) as e:
        lp.op(conn, owner, u["id"], "award", tid, None, 20, "  ", None, key())
    assert e.value.code == "bad_reason"
    free = tpl(conn, "Прочее")
    tx, _ = lp.op(conn, owner, u["id"], "award", free, None, 17, "за реферала", None, key())
    assert tx["delta"] == 17                                 # «Прочее» — любое целое


def test_deduct_only_bonus_and_protected_floor(conn, make_user):
    owner = setup(conn)
    u = make_user()
    ladder.manual_status(conn, owner, u["id"], "GRINDER", None, key())
    ladder.manual_lp(conn, owner, u["id"], 250, None, key())   # protected 200, bonus 50
    with pytest.raises(svc.ServiceError) as e:
        ladder.manual_lp(conn, owner, u["id"], 100, None, key())
    assert e.value.code == "protected_floor"                 # ниже защищённого минимума
    tid = tpl(conn, "Прочее", "deduct")                      # свободная сумма — чтобы проверить срез по бонусным
    tx, _ = lp.op(conn, owner, u["id"], "deduct", tid, None, 150, "брак", None, key())
    assert tx["delta"] == -50                                # списано только 50 бонусных
    assert svc.get_user(conn, u["id"])["lp_total"] == 200
    with pytest.raises(svc.ServiceError) as e:
        lp.op(conn, owner, u["id"], "deduct", tid, None, 10, "ещё", None, key())
    assert e.value.code == "nothing_to_deduct"               # бонусных 0


def test_status_change_recalculates_protected_keeps_bonus(conn, make_user):
    owner = setup(conn)
    u = make_user()
    ladder.manual_status(conn, owner, u["id"], "PRIME", None, key())
    ladder.manual_lp(conn, owner, u["id"], 1000, None, key())
    u = svc.get_user(conn, u["id"])
    assert ladder.balance(u) == {"total": 1000, "protected": 500, "bonus": 500}
    # 19.12 (просьба владельца): понижение снимает разницу несгораемых (500→400 = −100), бонус 500 сохраняется,
    # итог уменьшается до 900 (прежде итог оставался 1000, а бонус рос до 600 — модель заменена по слову владельца).
    ladder.manual_status(conn, owner, u["id"], "HUSTLER", None, key())
    u = svc.get_user(conn, u["id"])
    assert ladder.balance(u) == {"total": 900, "protected": 400, "bonus": 500}


def test_annul_separate_row_and_protected_floor(conn, make_user):
    owner = setup(conn)
    u = make_user()
    ladder.manual_status(conn, owner, u["id"], "GRINDER", None, key())
    ladder.manual_lp(conn, owner, u["id"], 250, None, key())   # bonus 50
    tid = tpl(conn, "Прочее")                                  # свободная сумма начисления
    award, _ = lp.op(conn, owner, u["id"], "award", tid, None, 100, "x", None, key())  # total 350 bonus 150
    dtid = tpl(conn, "Прочее", "deduct")
    lp.op(conn, owner, u["id"], "deduct", dtid, None, 150, "y", None, key())            # total 200 bonus 0
    orig, changed = lp.annul(conn, owner, award["id"], "ошибка", key())
    assert changed and orig["status"] == "annulled"
    assert svc.get_user(conn, u["id"])["lp_total"] == 200      # floor: защищённые не тронуты
    rows = conn.execute("SELECT * FROM lp_transactions WHERE user_id = ? ORDER BY id", (u["id"],)).fetchall()
    assert not any(r["kind"] == "annul" for r in rows)         # возврат 0 — отдельной записи нет
    _, again = lp.annul(conn, owner, award["id"], None, key())
    assert not again
    # обычное аннулирование начисления создаёт отдельную запись
    u2 = make_user(first="Пётр")
    ladder.manual_status(conn, owner, u2["id"], "GRINDER", None, key())
    ladder.manual_lp(conn, owner, u2["id"], 250, None, key())
    a2, _ = lp.op(conn, owner, u2["id"], "award", tid, None, 100, "x", None, key())  # bonus 150
    lp.annul(conn, owner, a2["id"], None, key())
    assert svc.get_user(conn, u2["id"])["lp_total"] == 250
    annul = conn.execute("SELECT * FROM lp_transactions WHERE user_id = ? AND kind = 'annul'", (u2["id"],)).fetchone()
    assert annul["delta"] == -100 and annul["linked_tx_id"] == a2["id"]


def test_recommendations_quality_and_performance(conn, make_user):
    owner = setup(conn)
    u = make_user()
    from datetime import date
    ws = date(2026, 10, 5)
    conn.execute(
        """INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, fact_volume, location, status,
                               report_state, training, created_at, updated_at)
           VALUES (?, ?, '16:00', '19:00', 200, 240, 'Европа', 'active', 'approved', 0, 't', 't')""",
        (u["id"], ws.isoformat()))
    rec = lp.recommendations(conn, u["id"], ws)
    assert rec["quality"]["amount"] == 30                    # pct 0 → +30
    assert rec["performance"]["amount"] == 10                # 120% → +10
    assert rec["performance"]["fulfillment"] == 120.0


def test_journal_stats_and_periods(conn, make_user):
    owner = setup(conn)
    u = make_user()
    tid = tpl(conn, "Помощь коллеге")
    dtid = tpl(conn, "Нарушение дисциплины", "deduct")
    # BROKE: защищённых 0, бонусные = весь баланс — начисление и списание без ручного режима
    lp.op(conn, owner, u["id"], "award", tid, None, 20, "x", None, key())
    lp.op(conn, owner, u["id"], "deduct", dtid, None, 10, "y", None, key())
    j = lp.journal(conn, owner, u["id"], "all")
    assert j["stats"] == {"awarded": 20, "deducted": 10, "net": 10}
    assert len(j["items"]) == 2 and j["items"][0]["author_name"]


def test_manual_mode_owner_only_and_silent(conn, make_user):
    owner = setup(conn)
    admin = make_user(first="Админ")
    conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (admin["id"],))
    admin = svc.get_user(conn, admin["id"])
    u = make_user(first="Женя")
    with pytest.raises(svc.ServiceError) as e:
        ladder.manual_status(conn, admin, u["id"], "PRIME", None, key())
    assert e.value.code == "owner_only"
    user, changed = ladder.manual_status(conn, owner, u["id"], "PRIME", "своё решение", key())
    assert changed and user["ladder_status"] == "PRIME"
    user, changed = ladder.manual_lp(conn, owner, u["id"], 666, None, key())
    assert changed and ladder.balance(user) == {"total": 666, "protected": 500, "bonus": 166}
    hist = ladder.status_history(conn, u["id"], staff_view=True)
    assert hist[0]["kind"] == "manual"
