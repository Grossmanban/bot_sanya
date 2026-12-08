"""01.12 LADDER (docs/tz-ladder.md §12–13): лидерборд LP — сортировка по общему балансу, мгновенный пересчёт
после операций, недельная динамика мест, неактивные помечены, уволенные/скрытые исключены, BROKE/0 видны;
два независимых тумблера защиты и серверное сокрытие идентификаторов от не-стаффа."""

from datetime import timedelta

from app import app_settings, ladder, lp
from app import services as svc
from app.timeutil import week_start, today_local

from .test_api import key


def setup(conn):
    app_settings.update(conn, {"ladder_enabled": True})
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


def set_lp(conn, uid, total, status="BROKE"):
    conn.execute("UPDATE users SET lp_total = ?, ladder_status = ? WHERE id = ?", (total, status, uid))


def test_sorting_and_immediate_recompute(conn, make_user):
    owner = setup(conn)
    a, b, c = (make_user(first=n) for n in ("Анна", "Борис", "Вера"))
    set_lp(conn, a["id"], 300)
    set_lp(conn, b["id"], 100)
    set_lp(conn, c["id"], 200)
    view = ladder.leaderboard(conn, owner)
    names = [i["name"].split()[1] for i in view["items"]]
    assert names.index("Анна") < names.index("Вера") < names.index("Борис")
    tid = conn.execute("SELECT id FROM lp_templates WHERE title = 'Прочее' AND kind = 'award'").fetchone()["id"]
    lp.op(conn, owner, b["id"], "award", tid, None, 250, "x", None, key())  # Борис 350 — сразу первый
    names = [i["name"].split()[1] for i in ladder.leaderboard(conn, owner)["items"]]
    assert names.index("Борис") < names.index("Анна") < names.index("Вера")


def test_inactive_excluded_and_newcomers(conn, make_user):
    owner = setup(conn)
    active = make_user(first="Активный")
    paused = make_user(first="Пауза")
    notworking = make_user(first="НеРаботает")
    blocked = make_user(first="Уволен")
    hidden = make_user(first="Скрытый")
    newbie = make_user(first="Новичок")
    set_lp(conn, active["id"], 100)
    conn.execute("UPDATE users SET account_state = 'paused' WHERE id = ?", (paused["id"],))
    conn.execute("UPDATE users SET work_status = 'not_working' WHERE id = ?", (notworking["id"],))
    conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (blocked["id"],))
    conn.execute("UPDATE users SET hidden_at = 't' WHERE id = ?", (hidden["id"],))
    view = ladder.leaderboard(conn, owner)
    names = {i["name"].split()[1]: i for i in view["items"]}
    assert "Уволен" not in names and "Скрытый" not in names
    assert names["Пауза"]["inactive"] and names["НеРаботает"]["inactive"]
    assert not names["Активный"]["inactive"]
    assert names["Новичок"]["lp"]["total"] == 0 and names["Новичок"]["status"] == "BROKE"


def test_week_delta(conn, make_user):
    owner = setup(conn)
    a, b = make_user(first="Анна"), make_user(first="Борис")
    set_lp(conn, a["id"], 300)
    set_lp(conn, b["id"], 100)
    prev = week_start(today_local()) - timedelta(days=7)
    ladder.snapshot_ranks(conn, prev)                 # Анна 1, Борис 2
    set_lp(conn, b["id"], 500)                        # Борис обгоняет
    view = ladder.leaderboard(conn, owner)
    by = {i["name"].split()[1]: i for i in view["items"]}
    assert by["Борис"]["week_delta"] == 1             # поднялся на 1
    assert by["Анна"]["week_delta"] == -1             # опустилась на 1


def test_protection_combinations_and_server_strip(conn, make_user):
    owner = setup(conn)
    u = make_user(first="Цель")
    set_lp(conn, u["id"], 500, "PRIME")
    plain = make_user(first="Зритель")
    anon = svc.get_user(conn, u["id"])["ladder_anon_no"]
    for hide, block in [(False, False), (True, False), (False, True), (True, True)]:
        app_settings.update(conn, {"ladder_hide_names": hide, "ladder_block_profiles": block})
        view = ladder.leaderboard(conn, plain)
        row = next(i for i in view["items"] if i["lp"]["total"] == 500)
        if hide or block:
            assert "user_id" not in row and "telegram_id" not in row and "username" not in row
        else:
            assert row["user_id"] == u["id"]
        if hide:
            assert row["name"] == f"Сотрудник №{anon}"
        else:
            assert row["name"].split()[1] == "Цель"
        # стафф всегда видит реальные данные и идентификаторы
        staff_row = next(i for i in ladder.leaderboard(conn, owner)["items"] if i["lp"]["total"] == 500)
        assert staff_row["user_id"] == u["id"] and staff_row["name"].split()[1] == "Цель"
    assert anon != u["id"]                            # условный номер не раскрывает id


def test_anon_numbers_unique(conn, make_user):
    setup(conn)
    users = [make_user(first=f"Чел{i}") for i in range(5)]
    nos = [svc.get_user(conn, u["id"])["ladder_anon_no"] for u in users]
    assert len(set(nos)) == 5 and all(n is not None for n in nos)
