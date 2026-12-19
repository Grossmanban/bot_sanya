"""19.12 (ТЗ единой индикации объёма дня): limits.day_summary — единый источник цифр дня
(Запрошено / Сделано / Лимит / %) для «Графика», шторки дня и админских «День / Распред / Распределение»;
видимость по ролям и настройкам, сферные сводки тренера/инструктора с командным лимитом для справки."""

from datetime import timedelta

from fastapi.testclient import TestClient

from app import app_settings, limits, networks
from app import services as svc
from app.api import create_app
from .test_api import headers, key
from .test_features import FakeNotifier, TODAY


def setup(conn, limit=400, show=True):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    app_settings.update(conn, {"team_limits_enabled": True, "team_daily_limit": limit,
                               "team_limits_show_remaining": show})
    return owner


def shift_on(conn, user, day, volume, fact=None, state=None, training=0):
    conn.execute(
        """INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, fact_volume, location,
                               status, report_state, training, created_at, updated_at)
           VALUES (?, ?, '16:00', '19:00', ?, ?, 'Европа', 'active', ?, ?, 't', 't')""",
        (user["id"], day.isoformat(), volume, fact, state, training))


def test_day_summary_formulas(conn, make_user):
    setup(conn, limit=400)
    u1, u2, u3 = make_user(first="Аня"), make_user(first="Боря"), make_user(first="Вика")
    shift_on(conn, u1, TODAY, 100, fact=80, state="approved")
    shift_on(conn, u2, TODAY, 50, fact=30, state="pending_review")
    conn.execute(
        "INSERT INTO limit_requests (user_id, shift_date, volume, status, created_at) VALUES (?, ?, 20, 'pending', 't')",
        (u3["id"], TODAY.isoformat()))
    s = limits.day_summary(conn, TODAY)
    assert s["requested"] == 170  # живые смены + pending-заявка
    assert s["done"] == 80  # только принятый факт
    assert s["pending_fact"] == 30  # на проверке — отдельно, не в «Сделано»
    assert s["people"] == 2
    assert s["limit"] == 400 and s["available"] == 230 and s["over"] == 0
    assert s["pct_done"] == 47 and s["pct_fill"] == 42  # round(42.5) = 42 — банковское округление Python

    # перебор сверх лимита: остаток 0, over явный, pct_fill > 100
    app_settings.update(conn, {"team_daily_limit": 150})
    s = limits.day_summary(conn, TODAY)
    assert s["available"] == 0 and s["over"] == 20 and s["pct_fill"] == 113

    # сделано больше запрошенного — pct_done не обрезается до 100
    conn.execute("UPDATE shifts SET fact_volume = 200 WHERE user_id = ?", (u1["id"],))
    assert limits.day_summary(conn, TODAY)["pct_done"] == 118

    # пустой день: процентов выполнения нет, заполнение — 0
    empty = limits.day_summary(conn, TODAY + timedelta(days=1))
    assert empty["requested"] == 0 and empty["pct_done"] is None and empty["pct_fill"] == 0

    # выключенные лимиты: цифры дня живут, лимита/остатка/перебора нет
    app_settings.update(conn, {"team_limits_enabled": False})
    s = limits.day_summary(conn, TODAY)
    assert s["requested"] == 170 and s["done"] == 200
    assert s["limit"] is None and s["available"] is None and s["over"] == 0 and s["pct_fill"] is None


def test_week_limits_visibility_four_roles(conn, make_user):
    owner = setup(conn, show=False)
    u = make_user(first="Сотр")
    shift_on(conn, u, TODAY, 100, fact=80, state="approved")
    days = [TODAY + timedelta(days=i) for i in range(-1, 6)]

    # обычный сотрудник при выключенной видимости: состояний много, цифр нет
    info = limits.week_limits(conn, svc.get_user(conn, u["id"]), days)
    d = next(x for x in info["days"] if x["date"] == TODAY.isoformat())
    assert info["show_numbers"] is False and info["is_staff"] is False
    assert d["limit"] is None and d["done"] is None and d["reserved"] is None
    assert d["pct_done"] is None and d["pct_fill"] is None and d["pending_fact"] is None
    assert d["state"] == "open"

    # руководитель видит всё всегда
    info = limits.week_limits(conn, owner, days)
    d = next(x for x in info["days"] if x["date"] == TODAY.isoformat())
    assert info["is_staff"] is True and info["show_numbers"] is True
    assert d["reserved"] == 100 and d["done"] == 80 and d["limit"] == 400
    assert d["pct_done"] == 80 and d["pct_fill"] == 25 and d["people"] == 1
    assert info["week"]["pct_done"] == 80

    # личный тумблер прошлых дней открывает цифры и сотруднику
    svc.set_limits_history(conn, owner, u["id"], True, key())
    info = limits.week_limits(conn, svc.get_user(conn, u["id"]), days)
    d = next(x for x in info["days"] if x["date"] == TODAY.isoformat())
    assert d["done"] == 80 and d["limit"] == 400 and d["pct_done"] == 80
    assert d["reserved"] == 100  # 19.12: личный тумблер открывает полную индикацию, как у руководителя

    # выключенная система: сотрудник не видит ничего, руководитель — цифры без лимита
    app_settings.update(conn, {"team_limits_enabled": False})
    assert limits.week_limits(conn, svc.get_user(conn, u["id"]), days) == {"enabled": False}
    info = limits.week_limits(conn, owner, days)
    d = next(x for x in info["days"] if x["date"] == TODAY.isoformat())
    assert info["enabled"] is False
    assert d["reserved"] == 100 and d["done"] == 80 and d["pct_done"] == 80
    assert d["limit"] is None and d["available"] is None and d["state"] == "open"


def test_admin_screens_volume_summary(conn, make_user):
    owner = setup(conn)
    north = networks.create(conn, owner, "Север", key())
    vera, u1, u2 = make_user(first="Вера"), make_user(first="Аня"), make_user(first="Боря")
    networks.set_trainer(conn, owner, north["id"], vera["id"], key())
    networks.set_member(conn, owner, u1["id"], north["id"], key())
    shift_on(conn, u1, TODAY, 100, fact=80, state="approved")
    shift_on(conn, u2, TODAY, 50)
    vera = svc.get_user(conn, vera["id"])

    with TestClient(create_app(conn, FakeNotifier(conn))) as client:
        ho, hv = headers(999), headers(vera["telegram_id"], "Вера", "Тренерова", "vera")
        # владелец: вся команда, без командной справки
        r = client.get(f"/api/admin/day?day={TODAY.isoformat()}", headers=ho)
        assert r.status_code == 200, r.text
        vs = r.json()["volume_summary"]
        assert vs["requested"] == 150 and vs["done"] == 80 and vs["limit"] == 400
        assert "team_requested" not in vs
        # тренер: своя сфера + командный лимит и справка
        r = client.get(f"/api/admin/day?day={TODAY.isoformat()}", headers=hv)
        vs = r.json()["volume_summary"]
        assert vs["requested"] == 100 and vs["done"] == 80 and vs["pct_done"] == 80
        assert vs["limit"] == 400 and vs["team_requested"] == 150 and vs["team_done"] == 80
        # распред и распределение — та же сводка
        r = client.get(f"/api/admin/raspred?date={TODAY.isoformat()}", headers=hv)
        assert r.status_code == 200, r.text
        vs = r.json()["volume_summary"]
        assert vs["requested"] == 100 and vs["team_requested"] == 150
        r = client.get(f"/api/admin/assign?day={TODAY.isoformat()}", headers=hv)
        assert r.status_code == 200, r.text
        vs = r.json()["volume_summary"]
        assert vs["requested"] == 100 and vs["team_requested"] == 150
        r = client.get(f"/api/admin/assign?day={TODAY.isoformat()}", headers=ho)
        vs = r.json()["volume_summary"]
        assert vs["requested"] == 150 and "team_requested" not in vs
