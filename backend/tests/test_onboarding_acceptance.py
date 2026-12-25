"""ТЗ 17.12 §21 (этап 10): сквозная приёмочная проверка по всем 24 критериям ТЗ в комплексе.

Каждый отдельный механизм проверен своим файлом (`test_questionnaire_experience`, `test_questionnaire_refresh`,
`test_training_day`, `test_training_waves`, `test_training_select`, `test_rating`, `test_onboarding_placement`,
`test_onboarding_rights`, `test_account_delete`); здесь проверяется, что весь путь кандидата от старой анкеты и
приглашений до перехода в штат, смены сети, прав, удаления и совместимости с остальными модулями работает вместе без
противоречий."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_settings, db, history, invites, networks, pending, permissions as perms, rating, recruiting, training, waves
from app import services as svc
from app.api import create_app
from .test_api import headers, key
from .test_features import FakeNotifier
from .test_recruiting import FORM, invited
from .test_training_waves import THU, TUE


def _cand(conn, make_user, ref, tg: int, name: str, days: list[int], comm: int = 7, exp: dict | None = None):
    u = make_user(first=name, last="Тестов", username=f"c{tg}", approve=False)
    assert invites.use(conn, u["telegram_id"], invites.current_ref(conn, ref))
    _, app = recruiting.submit(conn, {"id": u["telegram_id"], "username": f"c{tg}"}, {
        "full_name": f"Тестов {name}", "age": 23, "metro": "Чкаловская", "min_days": 3,
        "training_days": days, "communication": comm, "truthful": True, "consent": True,
        **(exp if exp is not None else {"exp_kind": "none"}),
    })
    return svc.get_user(conn, u["id"]), app


def test_criteria_1_to_6_9_10_15_to_17_manual_waves_load_overdue_and_noshow(conn, make_user):
    """1–2: ручное назначение без единой волны; 3–6: массовая волна по удобным дням, независимые ответы на разные
    даты, повторное нажатие; 9–10: обучающие на дату и предупреждение о перегрузке без блокировки; 15–17: 24 ч
    напоминание, 48 ч просрочка без удаления, неявка и повторное приглашение новой волной."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    ref, tr = make_user(first="Аня", last="Реф"), make_user(first="Пётр", last="Трен")
    tue, thu = date.fromisoformat(TUE), date.fromisoformat(THU)
    # 1–2: ручное назначение работает при пустой таблице волн
    _, manual = _cand(conn, make_user, ref, 9901, "Ручной", [1, 3])
    training.assign_trainer(conn, owner, manual["id"], tr["id"], key())
    training.schedule(conn, owner, manual["id"], tue, "11:00", "Азия", tr["id"], key())
    assert conn.execute("SELECT COUNT(*) FROM training_waves").fetchone()[0] == 0
    assert recruiting.get(conn, manual["id"])["status"] == "scheduled"

    # 3–4: массовая волна на вторник берёт только свободных на вторник (молчун + согласный + равный), не ручного и не четверг
    _, quiet = _cand(conn, make_user, ref, 9902, "Молчун", [1], comm=5)
    _, star = _cand(conn, make_user, ref, 9903, "Опытный", [1, 3], comm=9,
                    exp={"exp_kind": "people", "exp_people": ["Продажи"], "exp_duration": "1 год"})
    _, other = _cand(conn, make_user, ref, 9904, "Четверг", [3], comm=8)
    # 9: обучающие на дату — Пётр готов на одного
    training.set_day(conn, owner, TUE, [(tr["id"], 1)], key())
    assert tr["id"] in [t["id"] for t in training.day_view(conn, TUE)["trainers"] if t["recommended"] == 1]
    with TestClient(create_app(conn, FakeNotifier(conn))) as client:
        h = headers(999)
        mat = client.get(f"/api/admin/training-waves/new?date={TUE}", headers=h).json()
        pool_ids = [c["id"] for c in mat["candidates"]]
        assert quiet["id"] in pool_ids and star["id"] in pool_ids
        assert manual["id"] not in pool_ids and other["id"] not in pool_ids
        thu_ids = [c["id"] for c in client.get(f"/api/admin/training-waves/new?date={THU}", headers=h).json()["candidates"]]
        assert quiet["id"] not in thu_ids and star["id"] in thu_ids and other["id"] in thu_ids

    w1, _, _ = waves.create(conn, owner, TUE, "12:00", "Азия", [quiet["id"], star["id"]], [(tr["id"], 1)], key())
    inv1 = {r["application_id"]: r["id"] for r in conn.execute(
        "SELECT id, application_id FROM training_invitations WHERE wave_id = ?", (w1["id"],))}
    conn.execute("UPDATE training_invitations SET delivered = 1 WHERE wave_id = ?", (w1["id"],))
    # 5–6: ответы на разные даты хранятся независимо; повторное нажатие той же кнопки идемпотентно
    star_tg = svc.get_user(conn, star["user_id"])["telegram_id"]
    _, what = waves.answer(conn, star_tg, inv1[star["id"]], True)
    assert what == "saved"
    _, dup = waves.answer(conn, star_tg, inv1[star["id"]], True)
    assert dup == "same"
    w2, _, _ = waves.create(conn, owner, THU, "15:00", "Азия", [star["id"], other["id"]], [(tr["id"], 1)], key())
    inv2 = {r["application_id"]: r["id"] for r in conn.execute(
        "SELECT id, application_id FROM training_invitations WHERE wave_id = ?", (w2["id"],))}
    waves.answer(conn, star_tg, inv2[star["id"]], False)
    a1 = conn.execute("SELECT answer FROM training_invitations WHERE id = ?", (inv1[star["id"]],)).fetchone()[0]
    a2 = conn.execute("SELECT answer FROM training_invitations WHERE id = ?", (inv2[star["id"]],)).fetchone()[0]
    assert (a1, a2) == ("can", "cannot")

    # 15–16: через 24 ч напоминание, через 48 ч просрочка, через 72 ч кандидат не удалён
    sent25 = (svc.now_local() - timedelta(hours=25)).isoformat(timespec="seconds")
    conn.execute("UPDATE training_invitations SET invited_at = ? WHERE id = ?", (sent25, inv1[quiet["id"]]))
    waves.due(conn, svc.now_local())
    assert conn.execute("SELECT reminded_at FROM training_invitations WHERE id = ?", (inv1[quiet["id"]],)).fetchone()[0]
    sent49 = (svc.now_local() - timedelta(hours=49)).isoformat(timespec="seconds")
    conn.execute("UPDATE training_invitations SET invited_at = ? WHERE id = ?", (sent49, inv1[quiet["id"]]))
    waves.due(conn, svc.now_local())
    assert conn.execute("SELECT overdue_at FROM training_invitations WHERE id = ?", (inv1[quiet["id"]],)).fetchone()[0]
    sent73 = (svc.now_local() - timedelta(hours=73)).isoformat(timespec="seconds")
    conn.execute("UPDATE training_invitations SET invited_at = ? WHERE id = ?", (sent73, inv1[quiet["id"]]))
    waves.due(conn, svc.now_local())
    assert recruiting.get(conn, quiet["id"])["status"] == "new"

    # 10: при превышении рекомендуемой нагрузки (у Петра 1 место, берём двоих — Опытного и Молчуна) — 409, с force проходит
    with pytest.raises(svc.ServiceError) as x:
        waves.select(conn, owner, w1["id"], "12:00", "Азия",
                     [(star["id"], tr["id"]), (quiet["id"], tr["id"])], False, key())
    assert (x.value.code, x.value.status) == ("trainer_overloaded", 409)
    waves.select(conn, owner, w1["id"], "12:00", "Азия",
                 [(star["id"], tr["id"]), (quiet["id"], tr["id"])], True, key())
    # ответ после окончательного выбора уходит только в историю (late)
    _, late = waves.answer(conn, star_tg, inv1[star["id"]], False)
    assert late == "late"

    # 17: неявка фиксируется с приглашением волны, кандидат возвращается в активные и приглашается повторно новой волной
    training.cancel(conn, owner, quiet["id"], "Не пришёл", key(), kind="no_show")
    row = conn.execute("SELECT kind, invitation_id FROM training_cancellations WHERE application_id = ?",
                       (quiet["id"],)).fetchone()
    assert tuple(row) == ("no_show", inv1[quiet["id"]])
    assert recruiting.get(conn, quiet["id"])["status"] == "new"
    w3, _, _ = waves.create(conn, owner, TUE, "16:00", "Азия", [quiet["id"]], [(tr["id"], 2)], key())
    assert w3["id"] != w1["id"]


def test_criteria_7_8_11_12_18_rating_four_links_staffing_and_immutable_history(conn, make_user):
    """7–8: рейтинг из опыта/общения/дней/ожидания, порядок при равном рейтинге по времени ответа, выбор любого (в т.ч.
    слабее и без ответа); 11–12, 18: 4 связи не смешиваются, переход в штат в нужную сеть, последующая смена сети и
    руководителя не переписывает историю."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    ref = make_user(first="Аня", last="Реф")
    tr = make_user(first="Пётр", last="Трен")
    svc.set_role(conn, owner, tr["id"], "trainer", key())
    north = networks.create(conn, owner, "Север", key())
    south = networks.create(conn, owner, "Юг", key())
    maxim, oleg = make_user(first="Максим", last="Глава"), make_user(first="Олег", last="Глава")
    ira, zoya = make_user(first="Ира", last="Инстр"), make_user(first="Зоя", last="Инстр")
    networks.set_trainer(conn, owner, north["id"], maxim["id"], key())
    networks.set_trainer(conn, owner, south["id"], oleg["id"], key())
    for net, inst in ((north, ira), (south, zoya)):
        networks.set_member(conn, owner, inst["id"], net["id"], key())
        svc.set_role(conn, owner, inst["id"], "instructor", key())

    _, strong = _cand(conn, make_user, ref, 9911, "Сильный", [1, 3, 5], comm=9,
                      exp={"exp_kind": "both", "exp_sphere": "склад", "exp_people": ["Продажи"], "exp_duration": "2 года"})
    _, plain = _cand(conn, make_user, ref, 9912, "Простой", [1], comm=4, exp={"exp_kind": "none"})
    u_p1, peer1 = _cand(conn, make_user, ref, 9913, "Ранний", [1, 3], comm=7, exp={"exp_kind": "none"})
    u_p2, peer2 = _cand(conn, make_user, ref, 9914, "Поздний", [1, 3], comm=7, exp={"exp_kind": "none"})
    r_strong, r_plain = rating.rate(recruiting.get(conn, strong["id"])), rating.rate(recruiting.get(conn, plain["id"]))
    assert r_strong["score"] > r_plain["score"] and sum(p["points"] for p in r_strong["parts"]) == r_strong["score"]

    # 7: двое с равным рейтингом — кто ответил раньше, тот выше в «Я могу»
    w_eq, _, _ = waves.create(conn, owner, THU, "14:00", "Азия", [peer1["id"], peer2["id"]], [(tr["id"], 1)], key())
    inv_eq = {r["application_id"]: r["id"] for r in conn.execute(
        "SELECT id, application_id FROM training_invitations WHERE wave_id = ?", (w_eq["id"],))}
    t0 = (svc.now_local() - timedelta(minutes=30)).isoformat(timespec="seconds")
    t1 = (svc.now_local() - timedelta(minutes=10)).isoformat(timespec="seconds")
    waves.answer(conn, u_p1["telegram_id"], inv_eq[peer1["id"]], True)
    waves.answer(conn, u_p2["telegram_id"], inv_eq[peer2["id"]], True)
    conn.execute("UPDATE training_invitations SET answered_at = ? WHERE id = ?", (t1, inv_eq[peer1["id"]]))
    conn.execute("UPDATE training_invitations SET answered_at = ? WHERE id = ?", (t0, inv_eq[peer2["id"]]))
    can_order = [i["application_id"] for i in waves.wave_view(conn, w_eq["id"])["can"]]
    assert can_order == [peer2["id"], peer1["id"]]

    # 7: берём более слабого (и без ответа!) — рейтинг помогает, но не запрещает
    w, _, _ = waves.create(conn, owner, TUE, "14:00", "Азия", [plain["id"], strong["id"]], [(tr["id"], 2)], key())
    waves.select(conn, owner, w["id"], "14:00", "Азия", [(plain["id"], tr["id"])], False, key())
    app = recruiting.get(conn, plain["id"])
    # 11: обучающий Пётр не стал ни пригласившим (Аня), ни руководителем, ни сетью
    assert (app["referrer_id"], app["trainer_id"]) == (ref["id"], tr["id"])
    assert svc.get_user(conn, plain["user_id"])["network_id"] is None
    # 18: выдача доступа + приём сразу в «Север» под Иру
    training.start(conn, owner, app["id"], key(), north["id"], ira["id"])
    recruiting.confirm_stage(conn, owner, app["id"], 1, 5, 500, key())
    u = svc.get_user(conn, plain["user_id"])
    assert (u["network_id"], u["instructor_id"], u["status"]) == (north["id"], ira["id"], "approved")
    # 12: последующая смена сети и руководителя не переписывает прошлые события обучения
    before = history.items(conn, recruiting.get(conn, app["id"]))
    networks.place(conn, owner, u["id"], south["id"], zoya["id"])
    after = history.items(conn, recruiting.get(conn, app["id"]))
    tr_line = f"Азия · обучающий: {svc.full_name(tr)}"
    assert any(x["title"].startswith("Назначены дата и время") and x["text"] == tr_line for x in before)
    assert any(x["title"].startswith("Назначены дата и время") and x["text"] == tr_line for x in after)
    after_titles = [x["title"] for x in after]
    assert f"Сеть: «{north['name']}»" in after_titles and f"Переведён из сети «{north['name']}» в сеть «{south['name']}»" in after_titles
    assert f"Непосредственный руководитель: {svc.full_name(ira)}" in after_titles
    assert f"Непосредственный руководитель: {svc.full_name(zoya)}" in after_titles


def test_criteria_13_to_16_refresh_without_duplicates_and_decline(conn, make_user):
    """13: актуализация в той же строке без дублей; 14: отказ самого кандидата в статусе и вне активных; 15–16:
    напоминание 24 ч и просрочка 48 ч без автоудаления."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    ref = make_user(first="Аня", last="Реф")
    u1, old1 = _cand(conn, make_user, ref, 9921, "Старый1", [1])
    u2, old2 = _cand(conn, make_user, ref, 9922, "Старый2", [1])
    # старые анкеты до этапа 1 — без блока опыта (exp_kind IS NULL)
    conn.execute("UPDATE applications SET exp_kind = NULL WHERE id IN (?, ?)", (old1["id"], old2["id"]))
    recruiting.send_refresh(conn, owner, [old1["id"], old2["id"]], key())
    sent49 = (svc.now_local() - timedelta(hours=49)).isoformat(timespec="seconds")
    conn.execute("UPDATE applications SET refresh_sent_at = ? WHERE id IN (?, ?)", (sent49, old1["id"], old2["id"]))
    reminded, overdue = recruiting.refresh_due(conn, svc.now_local())
    assert len(reminded) == 2 and overdue == 2
    assert recruiting.get(conn, old1["id"])["refresh_overdue_at"] is not None
    # актуализация первого — та же строка, дубля нет, пометка просрочки снята
    recruiting.update(conn, {"id": u1["telegram_id"], "username": "c9921"}, {
        **FORM, "full_name": "Тестов Старый1", "exp_kind": "people", "exp_people": ["Продажи"],
        "application_id": old1["id"],
    })
    assert recruiting.get(conn, old1["id"])["refresh_state"] == "done"
    assert conn.execute("SELECT COUNT(*) FROM applications WHERE user_id = ?", (old1["user_id"],)).fetchone()[0] == 1
    # отказ второго — в «Отклонённые», вне активных, аккаунт не заблокирован
    recruiting.decline(conn, u2["telegram_id"], old2["id"])
    declined = recruiting.get(conn, old2["id"])
    assert (declined["status"], declined["reject_side"]) == ("rejected", "candidate")
    assert svc.get_user(conn, old2["user_id"])["account_state"] == "active"
    assert old2["id"] not in [a["id"] for a in recruiting.listing(conn, "new")]


def test_criteria_19_to_24_rights_deletion_compat_and_safe_migrations(conn, make_user):
    """19: 4 права в user_grants и отзыв права во время работы; 20–22: удаление только владельцу, данные пригласившего
    целы, повторная регистрация с нуля; 23–24: существующие функции работают, foreign_key_check пуст, схема 90."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    admin = make_user(first="Админ", last="Прав")
    svc.set_role(conn, owner, admin["id"], "admin", key())
    ref = make_user(first="Аня", last="Реф")
    # 19: все 4 новых права в существующей таблице user_grants; отзыв права сразу закрывает API (403)
    for cap in ("candidates_view", "training_assign", "training_waves", "training_confirm"):
        assert cap in perms.GRANTABLE
    helper = make_user(first="Помощник", last="Олег")
    svc.set_grants(conn, owner, helper["id"], {"training_waves": True}, key())
    assert perms.can(svc.get_user(conn, helper["id"]), "candidates_view")
    assert perms.can(svc.get_user(conn, helper["id"]), "training_waves")
    with TestClient(create_app(conn, FakeNotifier(conn))) as client:
        assert client.get("/api/admin/training-waves", headers=headers(helper["telegram_id"])).status_code == 200
        svc.set_grants(conn, owner, helper["id"], {"training_waves": False}, key())
        assert client.get("/api/admin/training-waves", headers=headers(helper["telegram_id"])).status_code == 403
        assert pending.counts(conn, svc.get_user(conn, helper["id"]))["training_requests"] == 0
    # 20: удаление — только владельцу
    assert perms.can(owner, "delete_accounts") and not perms.can(svc.get_user(conn, admin["id"]), "delete_accounts")
    assert "delete_accounts" not in perms.GRANTABLE
    # 21–22: удаляем приглашённого с бонусом — деньги и данные пригласившего целы, повторная регистрация с нуля
    u_del, app = _cand(conn, make_user, ref, 9931, "Уходящий", [1])
    training.assign_trainer(conn, owner, app["id"], owner["id"], key())
    training.start(conn, owner, app["id"], key())
    recruiting.confirm_stage(conn, owner, app["id"], 1, 5, 500, key())
    ref_before = conn.execute("SELECT COUNT(*) FROM financial_transactions WHERE user_id = ?", (ref["id"],)).fetchone()[0]
    assert ref_before >= 1
    svc.delete_account(conn, owner, app["user_id"], key())
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions WHERE user_id = ?", (ref["id"],)).fetchone()[0] == ref_before
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # повторная регистрация по живой ссылке того же пригласившего — с нуля
    assert invites.use(conn, u_del["telegram_id"], invites.current_ref(conn, ref))
    _, app2 = recruiting.submit(conn, {"id": u_del["telegram_id"], "username": "again_del"}, {
        **FORM, "full_name": "Новый Старый", "exp_kind": "none"})
    assert app2["referrer_id"] == ref["id"] and app2["status"] == "new"
    # 23–24: существующие функции (точки, смены, настройки) работают, схема 90, база цела
    pt = svc.create_point(conn, owner, "Тестовая точка", 5)
    res = svc.create_shift(conn, ref, date.today() + timedelta(days=1),
                           {"start_time": "10:00", "end_time": "18:00", "volume": 20, "location": pt["name"]}, key())
    assert res.changed and res.shift["location"] == pt["name"]
    app_settings.update(conn, {"reply_reminder_hours": 24})
    assert app_settings.get_all(conn)["reply_reminder_hours"] == 24
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) == 101
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
