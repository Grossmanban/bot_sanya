"""01.12 LADDER (docs/tz-ladder.md §12–13): лидерборд LP — сортировка по общему балансу, мгновенный пересчёт
после операций, недельная динамика мест, неактивные помечены, уволенные/скрытые исключены, BROKE/0 видны;
два независимых тумблера защиты и серверное сокрытие идентификаторов от не-стаффа.
08.12: имя в рейтинге — «Имя Ф.» для всех смотрящих (это экран сотрудника, не админка)."""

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
    ids = [i["user_id"] for i in view["items"]]
    assert ids.index(a["id"]) < ids.index(c["id"]) < ids.index(b["id"])
    assert next(i for i in view["items"] if i["user_id"] == a["id"])["name"] == "Анна П."
    tid = conn.execute("SELECT id FROM lp_templates WHERE title = 'Прочее' AND kind = 'award'").fetchone()["id"]
    lp.op(conn, owner, b["id"], "award", tid, None, 250, "x", None, key())  # Борис 350 — сразу первый
    ids = [i["user_id"] for i in ladder.leaderboard(conn, owner)["items"]]
    assert ids.index(b["id"]) < ids.index(a["id"]) < ids.index(c["id"])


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
    by = {i["user_id"]: i for i in view["items"]}
    assert blocked["id"] not in by and hidden["id"] not in by
    assert by[paused["id"]]["inactive"] and by[notworking["id"]]["inactive"]
    assert not by[active["id"]]["inactive"]
    assert by[newbie["id"]]["lp"]["total"] == 0 and by[newbie["id"]]["status"] == "BROKE"


def test_week_delta(conn, make_user):
    owner = setup(conn)
    a, b = make_user(first="Анна"), make_user(first="Борис")
    set_lp(conn, a["id"], 300)
    set_lp(conn, b["id"], 100)
    prev = week_start(today_local()) - timedelta(days=7)
    ladder.snapshot_ranks(conn, prev)                 # Анна 1, Борис 2
    set_lp(conn, b["id"], 500)                        # Борис обгоняет
    view = ladder.leaderboard(conn, owner)
    by = {i["user_id"]: i for i in view["items"]}
    assert by[b["id"]]["week_delta"] == 1             # поднялся на 1
    assert by[a["id"]]["week_delta"] == -1            # опустилась на 1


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
        # хотфикс 10.12: user_id остаётся и при защите (шторка достижений), Telegram-идентификаторы убираются
        assert row["user_id"] == u["id"]
        if hide or block:
            assert "telegram_id" not in row and "username" not in row
        else:
            assert row["telegram_id"] == u["telegram_id"]
        if hide:
            assert row["name"] == f"Сотрудник №{anon}"
        else:
            assert row["name"] == "Цель П."
        # стафф всегда видит идентификаторы; имя — «Имя Ф.» как у всех (08.12)
        staff_row = next(i for i in ladder.leaderboard(conn, owner)["items"] if i["lp"]["total"] == 500)
        assert staff_row["user_id"] == u["id"] and staff_row["name"] == "Цель П."
    assert anon != u["id"]                            # условный номер не раскрывает id


def test_anon_numbers_unique(conn, make_user):
    setup(conn)
    users = [make_user(first=f"Чел{i}") for i in range(5)]
    nos = [svc.get_user(conn, u["id"])["ladder_anon_no"] for u in users]
    assert len(set(nos)) == 5 and all(n is not None for n in nos)


def test_achievements_sheet_opens_under_protection(conn, make_user):
    """Хотфикс 10.12 (заказчик): «запретить переход на профиль» не запрещает смотреть достижения человека
    в рейтинге — шторка открывается и при защите; при hide_names имя анонимное, как в рейтинге."""
    from fastapi.testclient import TestClient
    from app.api import create_app
    from app.notify import Notifier
    from .test_api import headers

    setup(conn)
    u = make_user(first="Цель")
    set_lp(conn, u["id"], 500, "PRIME")
    plain = make_user(first="Зритель")
    anon = svc.get_user(conn, u["id"])["ladder_anon_no"]
    client = TestClient(create_app(conn, Notifier(None, conn)))
    ph = headers(plain["telegram_id"], "Зритель")
    for hide, block in [(False, True), (True, False), (True, True)]:
        app_settings.update(conn, {"ladder_hide_names": hide, "ladder_block_profiles": block})
        r = client.get(f"/api/ladder/user/{u['id']}/achievements", headers=ph)
        assert r.status_code == 200  # защита закрывает Telegram-переход, а не шторку достижений
        assert r.json()["name"] == (f"Сотрудник №{anon}" if hide else "Цель П.")
        row = next(i for i in ladder.leaderboard(conn, plain)["items"] if i["lp"]["total"] == 500)
        assert row["user_id"] == u["id"] and "username" not in row and "telegram_id" not in row
