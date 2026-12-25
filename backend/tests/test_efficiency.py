"""25.12 (ТЗ «Пешеходы» №2): слой «Эффективность» в аналитике — личная цель с поправкой на выданное
(за объём, который не выдали, не наказываем), зоны нормы с включительными границами (ровно 80% — «в норме»,
ровно 120% — «выше»), веса балльной оценки (сумма обязана быть 100 — иначе 422), границы оценки 0 и 100,
динамика к предыдущему периоду, флаги, область тренера/инструктора (только свои люди), exempt-сотрудники
и права маршрута (без analytics — 403). Оценка статусы LADDER и деньги не меняет."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import analytics, networks, services as svc
from app.api import create_app
from app.notify import Notifier

from .test_api import headers, key
from .test_features import P, THU, TODAY, approved, at

CFG = {"norm_uph": 10, "low_pct": 80, "high_pct": 120,
       "weight_fulfillment": 50, "weight_uph": 30, "weight_quality": 20}
OH = headers(999, "Саня", "Владелец", "boss")


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


def owner(conn):
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


def confirmed(conn, u, day, fact, submitted, volume=20, start="16:00", end="19:00", location="Европа"):
    """Смена с подтверждённым отчётом и контролируемым временем сдачи (как в test_analytics)."""
    s = svc.create_shift(conn, u, day, {**P, "volume": volume, "start_time": start, "end_time": end,
                                        "location": location}, svc.new_key(), today=day - timedelta(days=1)).shift
    approved(conn, u, s, fact, now=at(day, "19:30"))
    conn.execute("UPDATE reports SET submitted_at = ? WHERE shift_id = ?",
                 (at(day, submitted).isoformat(timespec="seconds"), s["id"]))
    return svc.get_shift(conn, s["id"])


def issued_day(conn, day, actual, plan):
    conn.execute("INSERT INTO day_actuals (day, actual, plan, met, set_by, set_at) VALUES (?, ?, ?, 0, 999, 't')",
                 (day.isoformat(), actual, plan))


def eff(conn, d_from=THU, d_to=THU, cfg=CFG, only=None, tolerance=0):
    return analytics.efficiency(conn, only, d_from, d_to, tolerance, cfg)


def row_of(out, u):
    return next(r for r in out["people"] if r["user_id"] == u["id"])


# ---------------------------------------------------------------- личная цель с поправкой на выданное


def test_goal_adjusted_by_issuance(conn, make_user):
    owner(conn)
    u1, u2 = make_user("Аня"), make_user("Боря")
    confirmed(conn, u1, THU, 25, "19:30", volume=50)
    confirmed(conn, u2, THU, 25, "19:30", volume=50)
    issued_day(conn, THU, actual=50, plan=100)  # команде выдали половину плана
    out = eff(conn)
    row = row_of(out, u1)
    assert row["requested"] == 50 and row["goal"] == 25 and row["accepted"] == 25
    assert row["fulfillment_pct"] == 100.0 and row["zone"] == "norm"
    assert "underfulfilled" not in row["flags"]  # за невыданные 25 штук не наказываем
    assert row["raw_pct"] == 50.0  # без поправки выполнение выглядело бы вдвое ниже
    assert out["team"]["issued"] == 50 and out["team"]["fulfillment_pct"] == 100.0


def test_goal_not_below_full_when_issued_over_plan(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30", volume=20)
    issued_day(conn, THU, actual=40, plan=20)  # выдача больше плана — поправка не больше 1
    row = row_of(eff(conn), u)
    assert row["goal"] == 20 and row["fulfillment_pct"] == 100.0


def test_day_without_issuance_keeps_full_goal(conn, make_user):
    """Дня без внесённой выдачи поправки нет: недостачу без данных не выдумываем (как в underwork)."""
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 25, "19:30", volume=50)
    row = row_of(eff(conn), u)
    assert row["goal"] == 50 and row["fulfillment_pct"] == 50.0
    assert row["zone"] == "low" and "underfulfilled" in row["flags"]
    assert row["recommendation"] == "Разобрать точку и условия, обучить"


# ---------------------------------------------------------------- зоны нормы: включительные границы


def test_zone_boundaries(conn, make_user):
    o = owner(conn)
    a, b = make_user("Аня"), make_user("Боря")
    c, d = make_user("Вера"), make_user("Гриша")
    confirmed(conn, a, THU, 16, "19:30", volume=20)  # ровно 80% — уже «в норме»
    confirmed(conn, b, THU, 15, "19:30", volume=20)  # 75% — ниже
    confirmed(conn, c, THU, 24, "19:30", volume=20)  # ровно 120% — уже «выше»
    confirmed(conn, d, THU, 23, "19:30", volume=20)  # 115% — пока «в норме»
    out = eff(conn)
    ra, rb = row_of(out, a), row_of(out, b)
    rc, rd = row_of(out, c), row_of(out, d)
    assert ra["zone"] == "norm" and ra["zone_ru"] == "в норме"
    assert rb["zone"] == "low"
    assert rc["zone"] == "high"
    assert rc["recommendation"] == "Кандидат на повышение: рассмотреть заявку на инструкторство"
    assert rd["zone"] == "norm" and rd["recommendation"] == "Сохранять статус"


def test_zone_none_without_goal(conn, make_user):
    owner(conn)
    u = make_user()
    out = eff(conn)
    row = row_of(out, u)
    assert row["requested"] == 0 and row["fulfillment_pct"] is None and row["zone"] is None
    assert row["score"] is None and row["recommendation"] == "Мало данных для оценки"
    assert out["team"]["summary"] == "Нет данных за период"


# ---------------------------------------------------------------- настройки и веса


def test_weights_must_sum_to_100(client, conn):
    owner(conn)
    r = client.patch("/api/admin/settings", json={"eff_weight_fulfillment": 60}, headers=OH)
    assert r.status_code == 422 and "ровно 100" in r.json()["detail"]
    r = client.patch("/api/admin/settings", json={"eff_weight_uph": 200}, headers=OH)
    assert r.status_code == 422  # вес — процент 0..100
    # нижняя граница зоны остаётся меньше верхней (пока верхняя — 120)
    r = client.patch("/api/admin/settings", json={"eff_low_pct": 130}, headers=OH)
    assert r.status_code == 422 and "ниже нормы" in r.json()["detail"]
    r = client.patch("/api/admin/settings", json={"eff_weight_fulfillment": 60, "eff_weight_uph": 25,
                                                  "eff_weight_quality": 15}, headers=OH)
    assert r.status_code == 200
    assert client.get("/api/admin/settings", headers=OH).json()["settings"]["eff_weight_fulfillment"] == 60
    r = client.patch("/api/admin/settings", json={"eff_high_pct": 150}, headers=OH)
    assert r.status_code == 200  # зона «выше нормы» бывает больше 100
    r = client.patch("/api/admin/settings", json={"eff_low_pct": 130, "eff_high_pct": 120}, headers=OH)
    assert r.status_code == 422  # 130 >= 120 — нельзя
    assert client.patch("/api/admin/settings", json={"eff_low_pct": 70, "eff_high_pct": 130}, headers=OH).status_code == 200


def test_efficiency_route_returns_settings_snapshot(client, conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30", volume=20)
    r = client.get(f"/api/admin/analytics/efficiency?from={THU}&to={THU}", headers=OH)
    assert r.status_code == 200
    data = r.json()
    assert data["settings"] == {"norm_uph": 10, "low_pct": 80, "high_pct": 120, "weight_fulfillment": 50,
                                "weight_uph": 30, "weight_quality": 20, "tolerance_hours": 0}
    assert data["from"] == THU.isoformat() and data["prev_from"] == TODAY.isoformat()
    # у владельца смен нет (оценка None — в конце списка), у сотрудника — своя строка
    assert u["id"] in {p["user_id"] for p in data["people"]}
    row = row_of(data, u)
    # выполнение 100, ед/час 5.71 (57.1% нормы), качества нет: (50×100 + 30×57.1) / 80 = 83.9
    assert row["score"] == 83.9
    assert data["team"]["done"] == 20


# ---------------------------------------------------------------- балльная оценка: границы и вес без данных


def test_score_bounds_and_renormalization(conn, make_user):
    owner(conn)
    a, b, c = make_user("Аня"), make_user("Боря"), make_user("Вера")
    confirmed(conn, a, THU, 20, "18:00", volume=20)  # 100% и ровно норма 10 ед/час
    analytics.set_quality(conn, owner(conn), a["id"], THU, 100, None, key())
    confirmed(conn, b, THU, 0, "18:00", volume=20)   # часы учтены, результат и качество — нули
    analytics.set_quality(conn, owner(conn), b["id"], THU, 0, None, key())
    confirmed(conn, c, THU, 16, "17:12", volume=20)  # 80% и 13.33 ед/час, оценки качества нет
    out = eff(conn)
    ra, rb, rc = row_of(out, a), row_of(out, b), row_of(out, c)
    assert ra["score"] == 100.0 and ra["quality_pct"] == 100.0
    assert rb["score"] == 0.0
    # вес качества (20) перераспределился между выполнением и ед/час: (50×80 + 30×100) / 80 = 87.5
    assert rc["score"] == 87.5 and rc["quality_pct"] is None


def test_people_sorted_by_score(conn, make_user):
    owner(conn)
    a, b, c = make_user("Аня"), make_user("Боря"), make_user("Вера")
    confirmed(conn, a, THU, 10, "19:30", volume=20)
    confirmed(conn, b, THU, 20, "18:00", volume=20)
    confirmed(conn, c, THU, 0, "18:00", volume=20)
    out = eff(conn)
    scored = [r["score"] for r in out["people"] if r["score"] is not None]
    assert scored == sorted(scored, reverse=True)
    assert out["people"][0]["name"] == "Петров Боря"
    assert all(r["score"] is None for r in out["people"] if r["user_id"] not in {a["id"], b["id"], c["id"]})


# ---------------------------------------------------------------- динамика к предыдущему периоду


def test_dynamics_to_previous_period(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, TODAY, 10, "19:30", volume=20)  # среда: 50%, 2.86 ед/час
    confirmed(conn, u, THU, 20, "18:00", volume=20)    # четверг: 100%, 10 ед/час
    issued_day(conn, THU, actual=20, plan=20)
    issued_day(conn, TODAY, actual=20, plan=20)
    row = row_of(eff(conn, THU, THU), u)
    assert row["dynamics"] == {"fulfillment": "up", "units_per_hour": "up"}
    out = eff(conn, THU, THU)
    assert out["team"]["dynamics"]["fulfillment"] == "up" and out["team"]["dynamics"]["units_per_hour"] == "up"
    # для среды предыдущего дня (вторник) данных нет — направление не выдумывается
    prev_row = row_of(eff(conn, TODAY, TODAY), u)
    assert prev_row["dynamics"] == {"fulfillment": None, "units_per_hour": None}


def test_dynamics_flat_and_down(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, TODAY, 20, "18:00", volume=20)  # среда: 100%, 10 ед/час
    confirmed(conn, u, THU, 20, "18:02", volume=20)    # четверг: 100%, 9.84 ед/час — разница меньше 2%
    row = row_of(eff(conn, THU, THU), u)
    assert row["dynamics"] == {"fulfillment": "flat", "units_per_hour": "flat"}
    v = make_user("Вера")
    confirmed(conn, v, TODAY, 20, "18:00", volume=20)
    confirmed(conn, v, THU, 10, "18:00", volume=20)    # падение вдвое — ▼
    assert row_of(eff(conn, THU, THU), v)["dynamics"] == {"fulfillment": "down", "units_per_hour": "down"}


# ---------------------------------------------------------------- флаги


def test_flags(conn, make_user):
    owner(conn)
    a, b, c = make_user("Аня"), make_user("Боря"), make_user("Вера")
    confirmed(conn, a, THU, 0, "18:30", volume=20)   # часы есть (2.5 ч), результата нет
    confirmed(conn, b, THU, 10, "19:30", volume=20)  # 2.86 ед/час — ниже нижней границы нормы (8)
    confirmed(conn, c, THU, 20, "18:00", volume=20)  # в норме — флагов нет
    out = eff(conn)
    ra, rb, rc = row_of(out, a), row_of(out, b), row_of(out, c)
    # нулевой факт при учтённых часах — и недовыполнение, и нулевой ед/час, и возможное бездействие
    assert ra["flags"] == ["underfulfilled", "low_uph", "idle_possible"]
    assert ra["zone"] == "low"
    assert "low_uph" in rb["flags"] and rb["units_per_hour"] == 2.86
    assert rc["flags"] == []


# ---------------------------------------------------------------- команда: сводка, PRIME, точки


def test_team_summary_and_prime(conn, make_user):
    owner(conn)
    u = make_user()
    conn.execute("UPDATE users SET ladder_status = 'PRIME' WHERE id = ?", (u["id"],))
    confirmed(conn, u, THU, 20, "18:00", volume=20)
    issued_day(conn, THU, actual=20, plan=20)
    out = eff(conn)
    t = out["team"]
    assert t["zone"] == "norm" and t["units_per_hour"] == 10.0 and t["norm_share"] == 100.0
    assert t["prime_uph"] == 10.0 and t["prime_count"] == 1
    assert t["summary"] == "Закрыли выданный объём (20 шт.) за 2.0 ч — 10.0 ед/час на человека — в норме (норма 10)"


def test_team_below_norm_when_slow(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 10, "19:30", volume=20)  # 2.86 ед/час на человека
    out = eff(conn)
    assert out["team"]["zone"] == "low" and out["team"]["norm_share"] == 28.6
    assert out["team"]["summary"].endswith("ниже нормы (норма 10)")
    assert out["team"]["prime_uph"] is None and out["team"]["prime_count"] == 0


def test_points_block(conn, make_user):
    o = owner(conn)
    svc.create_point(conn, o, "Европа", 2, bonus={"tiers": [{"from": 20, "amount": 50}], "days": [3]})
    u = make_user()
    confirmed(conn, u, THU, 20, "18:00", volume=20, location="Европа")
    out = eff(conn)
    assert len(out["points"]) == 1
    p = out["points"][0]
    assert p["name"] == "Европа" and p["registered"] and p["done"] == 20 and p["people"] == 1
    assert p["units_per_hour"] == 10.0 and p["zone"] == "norm"
    assert p["bonus_tiers"] == 1 and p["bonus_days"] == [3] and p["bonus_max"] == 50


def test_point_without_bonus_and_unregistered_location(conn, make_user):
    """Точки без надбавки — bonus пуст; свободный текст (точек нет) — строка с registered=False."""
    u = make_user()
    confirmed(conn, u, THU, 20, "18:00", volume=20, location="Где угодно")
    p = eff(conn)["points"][0]
    assert p["name"] == "Где угодно" and not p["registered"]
    assert p["bonus_tiers"] == 0 and p["bonus_max"] is None and p["created_at"] is None


# ---------------------------------------------------------------- тренеры, инструкторы, кандидаты


def team_world(conn, make_user):
    owner_ = owner(conn)
    north = networks.create(conn, owner_, "Север", key())
    vera = make_user("Вера")
    conn.execute("UPDATE users SET role = 'trainer' WHERE id = ?", (vera["id"],))
    networks.set_trainer(conn, owner_, north["id"], vera["id"], key())
    ivan = make_user("Иван")
    networks.set_member(conn, owner_, ivan["id"], north["id"], key())
    petya = make_user("Петя")
    networks.set_member(conn, owner_, petya["id"], north["id"], key())
    masha = make_user("Маша")  # без сети
    return owner_, vera, ivan, petya, masha


def test_trainer_scope_only_own_people(client, conn, make_user):
    _, vera, ivan, petya, masha = team_world(conn, make_user)
    confirmed(conn, ivan, THU, 20, "18:00", volume=20)
    confirmed(conn, masha, THU, 20, "18:00", volume=20)
    th = headers(vera["telegram_id"], "Вера", "Петрова", "vera")
    r = client.get(f"/api/admin/analytics/efficiency?from={THU}&to={THU}", headers=th)
    assert r.status_code == 200
    data = r.json()
    ids = {p["user_id"] for p in data["people"]}
    assert ivan["id"] in ids and petya["id"] in ids and masha["id"] not in ids
    # в сфере тренера — она сама (как в обычной аналитике) и два её человека; Маша из другой сети не видна
    assert data["team"]["people"] == 3 and data["team"]["done"] == 20
    assert len(data["trainers"]) == 1
    tr = data["trainers"][0]
    assert tr["leader_id"] == vera["id"] and tr["people"] == 2 and tr["done"] == 20
    assert tr["units_per_hour"] == 10.0 and tr["avg_fulfillment_pct"] == 100.0


def test_instructor_block_and_assigned_people(conn, make_user):
    _, vera, ivan, petya, masha = team_world(conn, make_user)
    conn.execute("UPDATE users SET role = 'instructor' WHERE id = ?", (ivan["id"],))
    conn.execute("UPDATE users SET instructor_id = ? WHERE id = ?", (ivan["id"], petya["id"]))
    confirmed(conn, petya, THU, 20, "18:00", volume=20)
    out = eff(conn)
    assert len(out["instructors"]) == 1
    ins = out["instructors"][0]
    assert ins["leader_id"] == ivan["id"] and ins["people"] == 1 and ins["done"] == 20


def test_candidate_week_assessment(conn, make_user):
    from app import ladder

    owner(conn)
    u = make_user()
    conn.execute("UPDATE users SET ladder_status = 'CHAMP' WHERE id = ?", (u["id"],))
    ladder.request_instructor(conn, svc.get_user(conn, u["id"]), key())  # живая заявка через существующий модуль
    confirmed(conn, u, THU, 20, "18:00", volume=20)  # своя работа за неделю окна
    # кандидат обучал одного кандидата в четверг
    conn.execute(
        """INSERT INTO applications (user_id, status, full_name, age, metro, min_days, training_days, communication,
           consent_at, created_at, training_date, training_time, training_location, trainer_id)
           VALUES (?, 'scheduled', 'Кандидат К', 20, 'Центр', 3, '[]', 5, 't', 't', ?, '10:00', 'Офис', ?)""",
        (u["id"], THU.isoformat(), u["id"]))
    out = eff(conn)
    assert len(out["candidates"]) == 1
    cand = out["candidates"][0]
    assert cand["user_id"] == u["id"] and cand["requested_at"]
    assert cand["window"] == {"from": THU.isoformat(), "to": THU.isoformat()}
    assert cand["own"]["done"] == 20 and cand["own"]["units_per_hour"] == 10.0
    assert cand["training"]["count"] == 1 and cand["training"]["statuses"] == {"scheduled": 1}
    assert cand["assigned_people"] == 0


# ---------------------------------------------------------------- сфера и права


def test_analytics_exempt_excluded(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "18:00", volume=20)
    conn.execute("UPDATE users SET analytics_exempt = 1 WHERE id = ?", (u["id"],))
    out = eff(conn)
    assert u["id"] not in {p["user_id"] for p in out["people"]}
    assert out["team"]["done"] == 0  # исключённый не считается и в итогах команды


def test_hidden_and_blocked_excluded(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "18:00", volume=20)
    svc.set_user_hidden(conn, owner(conn), u["id"], True, key())
    assert u["id"] not in {p["user_id"] for p in eff(conn)["people"]}


def test_route_forbidden_without_analytics(client, conn, make_user):
    owner(conn)
    u = make_user()
    uh = headers(u["telegram_id"], "Иван", "Петров", "ivan")
    assert client.get(f"/api/admin/analytics/efficiency?from={THU}&to={THU}", headers=uh).status_code == 403
    # тренер имеет право по роли, но видит только свою сеть — проверено в test_trainer_scope_only_own_people
    assert client.get(f"/api/admin/analytics/efficiency?from={THU}&to={THU}", headers=OH).status_code == 200


def test_manual_result_not_in_uph(conn, make_user):
    """Внесённый вручную факт идёт в выполнение, но ед/час по нему не выдумывается (защита manual)."""
    o = owner(conn)
    u = make_user()
    s = svc.create_shift(conn, u, THU, dict(P), svc.new_key(), today=TODAY).shift
    from app import reports
    reports.manual_result(conn, o, s["id"], 20, key())
    row = row_of(eff(conn), u)
    assert row["done"] == 20 and row["fulfillment_pct"] == 80.0  # 20/25
    assert row["units_per_hour"] is None and row["hours"] == 0.0
    assert row["score"] == 80.0  # только выполнение: (50×80) / 50
