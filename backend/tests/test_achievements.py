"""01.12 LADDER (docs/tz-ladder.md §15): достижения — каталог только владельца, автоопределение условия +
ручное подтверждение, одноразовость, награда LP как ручная операция, секретные, пересчёт при смене условий
(выданные сохраняются), топ-5 редких в лидерборде, ручная выдача."""

import json

import pytest

from app import achievements, app_settings, ladder, lp
from app import services as svc

from .test_api import key


def setup(conn):
    app_settings.update(conn, {"ladder_enabled": True})
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


def mkach(conn, owner, ctype="lp_balance", params=None, rarity="common", reward=None, secret=False, title="Достижение"):
    ach, _ = achievements.create_achievement(conn, owner, {
        "title": title, "description": "описание", "rarity": rarity, "icon": "star", "secret": secret,
        "condition_type": ctype, "condition_params": params or {"amount": 100}, "reward": reward or {}}, key())
    return ach


def trainer_of(conn, make_user, user):
    t = make_user(first="Тренер")
    conn.execute("UPDATE users SET role = 'trainer', network_id = 1 WHERE id = ?", (t["id"],))
    conn.execute("UPDATE users SET network_id = 1 WHERE id = ?", (user["id"],))
    return svc.get_user(conn, t["id"])


def test_detect_confirm_reward_and_one_time(conn, make_user):
    owner = setup(conn)
    u = make_user()
    trainer = trainer_of(conn, make_user, u)
    ach = mkach(conn, owner, reward={"lp": 50})
    assert achievements.detect(conn) == []                 # условие не выполнено (0 LP)
    conn.execute("UPDATE users SET lp_total = 100 WHERE id = ?", (u["id"],))
    created = achievements.detect(conn)
    assert len(created) == 1
    claim_id = created[0]["claim"]
    claim, info, changed = achievements.decide_claim(conn, trainer, claim_id, True, "молодец", key())
    assert changed and claim["status"] == "confirmed" and info["reward_tx"]["delta"] == 50
    u2 = svc.get_user(conn, u["id"])
    assert u2["lp_total"] == 150                            # награда проведена как ручная операция
    tx = conn.execute("SELECT * FROM lp_transactions WHERE user_id = ? AND category = 'Достижение'", (u["id"],)).fetchone()
    assert tx["kind"] == "award"
    assert achievements.detect(conn) == []                 # повторно не детектится
    _, _, again = achievements.decide_claim(conn, trainer, claim_id, True, None, key())
    assert not again


def test_condition_change_keeps_earned_recalculates_rest(conn, make_user):
    owner = setup(conn)
    u = make_user()
    conn.execute("UPDATE users SET lp_total = 100 WHERE id = ?", (u["id"],))
    ach = mkach(conn, owner)
    achievements.detect(conn)
    cid = conn.execute("SELECT id FROM ladder_achievement_claims WHERE user_id = ?", (u["id"],)).fetchone()["id"]
    achievements.decide_claim(conn, owner, cid, True, None, key())
    achievements.update_achievement(conn, owner, ach["id"], {"condition_params": {"amount": 200}}, key())
    a2 = achievements._ach(conn, ach["id"])
    assert a2["version"] == 2
    assert conn.execute("SELECT COUNT(*) FROM ladder_achievement_versions WHERE achievement_id = ?", (ach["id"],)).fetchone()[0] == 1
    assert conn.execute("SELECT status FROM ladder_achievement_claims WHERE id = ?", (cid,)).fetchone()["status"] == "confirmed"
    other = make_user(first="Другой")
    conn.execute("UPDATE users SET lp_total = 150 WHERE id = ?", (other["id"],))
    assert achievements.detect(conn) == []                 # 150 < 200 — не выполнено
    conn.execute("UPDATE users SET lp_total = 200 WHERE id = ?", (other["id"],))
    assert len(achievements.detect(conn)) == 1


def test_condition_not_met_at_confirm(conn, make_user):
    owner = setup(conn)
    u = make_user()
    conn.execute("UPDATE users SET lp_total = 100 WHERE id = ?", (u["id"],))
    mkach(conn, owner)
    achievements.detect(conn)
    cid = conn.execute("SELECT id FROM ladder_achievement_claims WHERE user_id = ?", (u["id"],)).fetchone()["id"]
    conn.execute("UPDATE users SET lp_total = 50 WHERE id = ?", (u["id"],))
    with pytest.raises(svc.ServiceError) as e:
        achievements.decide_claim(conn, owner, cid, True, None, key())
    assert e.value.code == "condition_not_met"


def test_secret_masking_and_records(conn, make_user):
    owner = setup(conn)
    u = make_user()
    ach = mkach(conn, owner, secret=True, title="Секрет")
    view = achievements.my_achievements(conn, u)
    entry = next(c for c in view["catalog"] if c["id"] == ach["id"])
    assert entry["secret"] and "title" not in entry
    conn.execute("UPDATE users SET lp_total = 100 WHERE id = ?", (u["id"],))
    achievements.detect(conn)
    cid = conn.execute("SELECT id FROM ladder_achievement_claims WHERE user_id = ?", (u["id"],)).fetchone()["id"]
    achievements.decide_claim(conn, owner, cid, True, None, key())
    view = achievements.my_achievements(conn, svc.get_user(conn, u["id"]))
    entry = next(c for c in view["catalog"] if c["id"] == ach["id"])
    assert entry["confirmed"] and entry["title"] == "Секрет"
    assert view["records"]["highest_status"] == "BROKE"


def test_top5_by_rarity(conn, make_user):
    owner = setup(conn)
    u = make_user()
    rarities = ["common", "uncommon", "rare", "epic", "legendary", "rare"]
    ids = []
    for i, r in enumerate(rarities):
        a = mkach(conn, owner, ctype="manual", rarity=r, title=f"А{i}")
        conn.execute("INSERT INTO ladder_achievement_claims (achievement_id, user_id, status, detected_at, decided_at) "
                     "VALUES (?, ?, 'confirmed', 't', 't')", (a["id"], u["id"]))
        ids.append(a["id"])
    top = achievements.top5(conn, u["id"])
    assert len(top) == 5
    assert [t["rarity"] for t in top] == ["legendary", "epic", "rare", "rare", "uncommon"]


def test_manual_claim_and_permissions(conn, make_user):
    owner = setup(conn)
    u = make_user()
    trainer = trainer_of(conn, make_user, u)
    ach = mkach(conn, owner, ctype="manual", title="Особое")
    claim, changed = achievements.create_manual_claim(conn, trainer, ach["id"], u["id"], "за вклад", key())
    assert changed
    _, info, ok = achievements.decide_claim(conn, trainer, claim["id"], True, None, key())
    assert ok and info
    # не-manual нельзя выдать вручную
    auto = mkach(conn, owner, title="Авто")
    with pytest.raises(svc.ServiceError) as e:
        achievements.create_manual_claim(conn, trainer, auto["id"], u["id"], "x", key())
    assert e.value.code == "not_manual"
    # каталог — только владелец
    admin = make_user(first="Админ")
    conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (admin["id"],))
    admin = svc.get_user(conn, admin["id"])
    with pytest.raises(svc.ServiceError) as e:
        achievements.create_achievement(conn, admin, {"title": "X", "rarity": "common", "condition_type": "manual"}, key())
    assert e.value.code == "owner_only"
    # тренер не подтверждает чужую сеть
    outsider = make_user(first="Чужой")
    conn.execute("UPDATE users SET network_id = 2, lp_total = 100 WHERE id = ?", (outsider["id"],))
    mkach(conn, owner, title="Чужое")
    achievements.detect(conn)
    ocid = conn.execute("SELECT id FROM ladder_achievement_claims WHERE user_id = ?", (outsider["id"],)).fetchone()["id"]
    with pytest.raises(svc.ServiceError) as e:
        achievements.decide_claim(conn, trainer, ocid, True, None, key())
    assert e.value.code == "forbidden"


def test_partial_update_keeps_other_fields(conn, make_user):
    """10.12: тумблер каталога шлёт только enabled, редактор — без enabled. None из pydantic-модели не должен
    ни ронять проверку типа условия («Неизвестный тип условия» при включении), ни молча выключать достижение."""
    from fastapi.testclient import TestClient

    from app.api import create_app

    from .test_api import headers
    from .test_features import FakeNotifier
    owner = setup(conn)
    ach = mkach(conn, owner, ctype="status_reached", params={"status": "GRINDER"})
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.patch(f"/api/admin/achievements/{ach['id']}", json={"enabled": False, "idempotency_key": key()}, headers=h)
    assert r.status_code == 200
    a = r.json()["achievement"]
    assert not a["enabled"] and a["condition_type"] == "status_reached"
    r = client.patch(f"/api/admin/achievements/{ach['id']}", json={"enabled": True, "idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and r.json()["achievement"]["enabled"]
    r = client.patch(f"/api/admin/achievements/{ach['id']}", json={"title": "Новое имя", "idempotency_key": key()}, headers=h)
    assert r.status_code == 200
    a = r.json()["achievement"]
    assert a["title"] == "Новое имя" and a["enabled"]
    assert a["condition_params"] == {"status": "GRINDER"}


def test_icon_image_public_list_and_revoke(conn, make_user):
    """10.12: своя картинка достижения (квадрат PNG), публичный список из рейтинга и отзыв ошибочной выдачи
    со списанием награды LP из бонусных."""
    from fastapi.testclient import TestClient

    from app import media
    from app.api import create_app

    from .test_api import headers
    from .test_features import FakeNotifier
    owner = setup(conn)
    u = make_user()
    trainer = trainer_of(conn, make_user, u)
    ach = mkach(conn, owner, reward={"lp": 50})
    fid = media.save_local(b"\x89PNG-fake", "png")
    a, changed = achievements.update_achievement(conn, owner, ach["id"], {"icon_image": fid}, key())
    assert changed and a["icon_image"] == fid and a["icon_url"].startswith("/api/media/achievement/")
    a, _ = achievements.update_achievement(conn, owner, ach["id"], {"enabled": True}, key())
    assert a["icon_image"] == fid                      # partial-обновление не стирает картинку
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    assert client.get(a["icon_url"]).status_code == 200
    a, _ = achievements.update_achievement(conn, owner, ach["id"], {"icon_image": ""}, key())
    assert a["icon_image"] is None and a["icon_url"] is None
    achievements.update_achievement(conn, owner, ach["id"], {"icon_image": fid}, key())

    conn.execute("UPDATE users SET lp_total = 100 WHERE id = ?", (u["id"],))
    created = achievements.detect(conn)
    claim, _, _ = achievements.decide_claim(conn, trainer, created[0]["claim"], True, None, key())
    assert svc.get_user(conn, u["id"])["lp_total"] == 150
    pub = achievements.user_achievements(conn, u["id"])
    assert len(pub) == 1 and pub[0]["icon_url"] and pub[0]["earned_at"]
    revoked, changed, info = achievements.revoke_claim(conn, owner, claim["id"], key())
    assert changed and revoked["status"] == "revoked" and info["deducted_lp"] == 50
    assert svc.get_user(conn, u["id"])["lp_total"] == 100      # награда списана, защищённые не тронуты
    assert achievements.user_achievements(conn, u["id"]) == [] and achievements.top5(conn, u["id"]) == []
    assert len(achievements.detect(conn)) == 1                 # выполненное условие снова предлагается
    with pytest.raises(svc.ServiceError) as e:
        achievements.revoke_claim(conn, owner, claim["id"], key())
    assert e.value.code == "not_confirmed"


def test_rejected_claim_not_reproposed_and_history_cleanup(conn, make_user):
    """11.12 (хотфикс заказчика): отклонённая заявка не возвращается каждым тиком; владелец чистит тестовую
    историю статусов, чтобы условие «достигнут статус» перестало выполняться."""
    owner = setup(conn)
    u = make_user()
    ach = mkach(conn, owner, ctype="status_reached", params={"status": "GRINDER"}, title="Начало положено")
    # владелец тестировал рейтинг: вручную присвоил GRINDER и вернул BROKE — история хранит GRINDER
    ladder.manual_status(conn, owner, u["id"], "GRINDER", "тест", key())
    ladder.manual_status(conn, owner, u["id"], "BROKE", "тест", key())
    u = svc.get_user(conn, u["id"])
    assert u["ladder_status"] == "BROKE"
    assert achievements.progress(conn, u, ach)["met"]          # условие выполнено по истории
    created = achievements.detect(conn)
    assert len(created) == 1
    claim, _, changed = achievements.decide_claim(conn, owner, created[0]["claim"], False, "не положено", key())
    assert changed and claim["status"] == "rejected"
    assert achievements.detect(conn) == []                     # отклонение окончательное — не возвращается
    assert achievements.detect(conn) == []
    # чистка истории: удаляем тестовую запись GRINDER — условие больше не выполняется
    hist = ladder.status_history(conn, u["id"], staff_view=True)
    grinder = [h for h in hist if h["new_status"] == "GRINDER"]
    assert len(grinder) == 1
    row, changed = ladder.delete_history(conn, owner, u["id"], grinder[0]["id"], key())
    assert changed and row["new_status"] == "GRINDER"
    u = svc.get_user(conn, u["id"])
    assert u["ladder_status"] == "BROKE"                       # текущий статус не изменился
    assert not achievements.progress(conn, u, ach)["met"]
    assert achievements.detect(conn) == []


def test_user_achievements_sorted_by_rarity(conn, make_user):
    """11.12 (просьба заказчика): шторка достижений из рейтинга — по редкости по убыванию (легендарные сверху),
    внутри одной редкости — сначала недавно полученные."""
    owner = setup(conn)
    u = make_user()
    order = ["legendary", "epic", "rare", "uncommon", "common"]
    # легендарное создаётся первым (меньший id) — сортировка по id/дате дала бы обратный порядок
    for r in order:
        mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, rarity=r, title=f"Д {r}")
    created = [c for c in achievements.detect(conn) if c["user"]["id"] == u["id"]]
    assert len(created) == 5
    for c in created:
        achievements.decide_claim(conn, owner, c["claim"], True, None, key())
    items = achievements.user_achievements(conn, u["id"])
    assert [a["rarity"] for a in items] == order               # по редкости, не по дате/id
    # внутри редкости — по дате получения по убыванию (даты задаём явно)
    mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, rarity="rare", title="Редкое старое")
    mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, rarity="rare", title="Редкое новое")
    created2 = [c for c in achievements.detect(conn) if c["user"]["id"] == u["id"]]
    cid = {c["achievement"]["title"]: c["claim"] for c in created2}
    achievements.decide_claim(conn, owner, cid["Редкое старое"], True, None, key())
    achievements.decide_claim(conn, owner, cid["Редкое новое"], True, None, key())
    conn.execute("UPDATE ladder_achievement_claims SET decided_at = '2026-12-01T10:00:00' WHERE id = ?", (cid["Редкое старое"],))
    conn.execute("UPDATE ladder_achievement_claims SET decided_at = '2026-12-05T10:00:00' WHERE id = ?", (cid["Редкое новое"],))
    base_rare = next(c["claim"] for c in created if c["achievement"]["rarity"] == "rare")
    conn.execute("UPDATE ladder_achievement_claims SET decided_at = '2026-12-03T10:00:00' WHERE id = ?", (base_rare,))
    rares = [a["title"] for a in achievements.user_achievements(conn, u["id"]) if a["rarity"] == "rare"]
    assert rares == ["Редкое новое", "Д rare", "Редкое старое"]


def test_reward_reconcile_both_directions(conn, make_user):
    """11.12 (просьба заказчика): награда у уже выданных сверяется с каталогом в обе стороны."""
    owner = setup(conn)
    u = make_user()
    trainer = trainer_of(conn, make_user, u)
    ach = mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, reward={"lp": 50})
    created = [c for c in achievements.detect(conn) if c["user"]["id"] == u["id"]]
    cid = created[0]["claim"]
    achievements.decide_claim(conn, owner, cid, True, None, key())
    assert svc.get_user(conn, u["id"])["lp_total"] == 50
    assert conn.execute("SELECT reward_lp FROM ladder_achievement_claims WHERE id = ?", (cid,)).fetchone()["reward_lp"] == 50
    achievements.update_achievement(conn, owner, ach["id"], {"reward": {}}, key())          # убрали → −50
    assert svc.get_user(conn, u["id"])["lp_total"] == 0
    assert conn.execute("SELECT reward_lp FROM ladder_achievement_claims WHERE id = ?", (cid,)).fetchone()["reward_lp"] == 0
    achievements.update_achievement(conn, owner, ach["id"], {"reward": {"lp": 100}}, key())  # увеличили → +100
    assert svc.get_user(conn, u["id"])["lp_total"] == 100
    achievements.update_achievement(conn, owner, ach["id"], {"reward": {"lp": 30}}, key())   # уменьшили → −70
    assert svc.get_user(conn, u["id"])["lp_total"] == 30
    assert conn.execute("SELECT reward_lp FROM ladder_achievement_claims WHERE id = ?", (cid,)).fetchone()["reward_lp"] == 30
    k = key()                                                                                # идемпотентность
    achievements.update_achievement(conn, owner, ach["id"], {"reward": {}}, k)
    assert svc.get_user(conn, u["id"])["lp_total"] == 0
    achievements.update_achievement(conn, owner, ach["id"], {"reward": {}}, k)
    assert svc.get_user(conn, u["id"])["lp_total"] == 0
    with pytest.raises(svc.ServiceError) as e:                                               # каталог — только владелец
        achievements.update_achievement(conn, trainer, ach["id"], {"reward": {"lp": 999}}, key())
    assert e.value.code == "owner_only"


def test_reward_reconcile_protected_floor(conn, make_user):
    """Вычет режет только бонусные LP; защищённые не трогаются, остаток остаётся в reward_lp."""
    owner = setup(conn)
    u = make_user()
    conn.execute("UPDATE users SET ladder_status = 'GRINDER', lp_total = 200 WHERE id = ?", (u["id"],))
    u = svc.get_user(conn, u["id"])
    ach = mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, reward={"lp": 50})
    created = [c for c in achievements.detect(conn) if c["user"]["id"] == u["id"]]
    cid = created[0]["claim"]
    achievements.decide_claim(conn, owner, cid, True, None, key())
    assert svc.get_user(conn, u["id"])["lp_total"] == 250                       # 200 защищённых + 50 бонусных
    lp._apply_op(conn, owner, svc.get_user(conn, u["id"]), "deduct", None, "Прочее", 40, "трата", None, key())
    assert svc.get_user(conn, u["id"])["lp_total"] == 210                       # бонусных осталось 10
    achievements.update_achievement(conn, owner, ach["id"], {"reward": {}}, key())
    assert svc.get_user(conn, u["id"])["lp_total"] == 200                       # списан только бонус 10
    assert conn.execute("SELECT reward_lp FROM ladder_achievement_claims WHERE id = ?", (cid,)).fetchone()["reward_lp"] == 40


def test_unique_hidden_and_catalog_order(conn, make_user):
    """Уникальное не показывается до получения; каталог — видимые по возрастанию редкости, секретные внизу."""
    owner = setup(conn)
    u = make_user()
    mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, rarity="legendary", title="Вид легендарное")
    mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, rarity="common", title="Вид обычное")
    mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, rarity="rare", title="Вид редкое")
    mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, rarity="epic", secret=True, title="Секретное")
    uni = mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, rarity="legendary", title="Уникальное")
    achievements.update_achievement(conn, owner, uni["id"], {"unique": True}, key())
    cat = achievements.my_achievements(conn, u)["catalog"]
    assert "Уникальное" not in [a.get("title") for a in cat]                    # скрыто полностью до получения
    vis = [a for a in cat if not (a.get("secret") and not a["confirmed"])]
    assert [a["rarity"] for a in vis] == ["common", "rare", "legendary"]         # по возрастанию редкости
    assert cat[-1]["secret"] and not cat[-1]["confirmed"]                       # секретная заглушка внизу
    created = [c for c in achievements.detect(conn) if c["user"]["id"] == u["id"]]
    uc = next(c for c in created if c["achievement"]["id"] == uni["id"])
    achievements.decide_claim(conn, owner, uc["claim"], True, None, key())
    cat2 = achievements.my_achievements(conn, u)["catalog"]
    assert any(a.get("title") == "Уникальное" and a["confirmed"] for a in cat2)  # получено → появилось


def test_revoke_after_reconcile_uses_granted(conn, make_user):
    """Отзыв списывает начисленный net reward_lp, а не награду каталога."""
    owner = setup(conn)
    u = make_user()
    ach = mkach(conn, owner, ctype="lp_balance", params={"amount": 0}, reward={"lp": 50})
    created = [c for c in achievements.detect(conn) if c["user"]["id"] == u["id"]]
    cid = created[0]["claim"]
    achievements.decide_claim(conn, owner, cid, True, None, key())
    achievements.update_achievement(conn, owner, ach["id"], {"reward": {"lp": 30}}, key())
    assert svc.get_user(conn, u["id"])["lp_total"] == 30
    _, changed, info = achievements.revoke_claim(conn, owner, cid, key())
    assert changed and info["deducted_lp"] == 30
    assert svc.get_user(conn, u["id"])["lp_total"] == 0


def test_notifications_russian_rarity_and_revoke(conn, make_user):
    """10.12 хотфикс: редкость в уведомлениях по-русски; при отзыве человеку уходит сообщение
    с реально списанной суммой (не больше бонусных LP)."""
    import asyncio

    from .test_features import FakeNotifier
    owner = setup(conn)
    u = make_user()
    trainer = trainer_of(conn, make_user, u)
    ach = mkach(conn, owner, rarity="legendary", reward={"lp": 50})
    conn.execute("UPDATE users SET lp_total = 100 WHERE id = ?", (u["id"],))
    claim, _, _ = achievements.decide_claim(conn, trainer, achievements.detect(conn)[0]["claim"], True, None, key())
    n = FakeNotifier(conn)
    asyncio.run(n.achievement_confirmed(svc.get_user(conn, u["id"]), ach, None))
    text = n.sent[-1][1]
    assert "Редкость: Легендарное" in text and "legendary" not in text

    _, changed, info = achievements.revoke_claim(conn, owner, claim["id"], key())
    assert changed and info["deducted_lp"] == 50
    asyncio.run(n.achievement_revoked(svc.get_user(conn, u["id"]), info["achievement"], info["deducted_lp"]))
    text = n.sent[-1][1]
    assert "Достижение отозвано" in text and "−50 LP" in text

    # бонусных меньше награды — списывается остаток, сообщение о фактической сумме
    v = make_user(first="Мало")
    conn.execute("UPDATE users SET network_id = 1 WHERE id = ?", (v["id"],))
    conn.execute("UPDATE users SET lp_total = 100 WHERE id = ?", (v["id"],))
    mkach(conn, owner, reward={"lp": 50}, title="Второе")
    cand = [c for c in achievements.detect(conn) if c["user"]["id"] == v["id"] and c["achievement"]["title"] == "Второе"]
    claim2, _, _ = achievements.decide_claim(conn, trainer, cand[0]["claim"], True, None, key())
    conn.execute("UPDATE users SET lp_total = 20 WHERE id = ?", (v["id"],))
    _, changed2, info2 = achievements.revoke_claim(conn, owner, claim2["id"], key())
    assert changed2 and info2["deducted_lp"] == 20
    asyncio.run(n.achievement_revoked(svc.get_user(conn, v["id"]), info2["achievement"], info2["deducted_lp"]))
    assert "−20 LP" in n.sent[-1][1]


def test_user_achievements_endpoint_protection(conn, make_user):
    """10.12: шторка достижений из рейтинга. Хотфикс 10.12 (заказчик): защита закрывает переход в Telegram-профиль,
    а не просмотр достижений — эндпоинт открыт и при защите; при hide_names имя анонимное, как в рейтинге."""
    from fastapi.testclient import TestClient

    from app.api import create_app

    from .test_api import headers
    from .test_features import FakeNotifier
    setup(conn)
    u = make_user()
    other = make_user(first="Другой")
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    hu = headers(u["telegram_id"], u["first_name"], u["last_name"], u["username"])
    assert client.get(f"/api/ladder/user/{u['id']}/achievements", headers=hu).status_code == 200
    assert client.get(f"/api/ladder/user/{other['id']}/achievements", headers=hu).status_code == 200
    app_settings.update(conn, {"ladder_block_profiles": True})
    assert client.get(f"/api/ladder/user/{other['id']}/achievements", headers=hu).status_code == 200
    assert client.get(f"/api/ladder/user/{u['id']}/achievements", headers=hu).status_code == 200
    app_settings.update(conn, {"ladder_hide_names": True})
    anon = svc.get_user(conn, other["id"])["ladder_anon_no"]
    assert client.get(f"/api/ladder/user/{other['id']}/achievements", headers=hu).json()["name"] == f"Сотрудник №{anon}"
    ho = headers(999, "Саня", "Владелец", "boss")
    assert client.get(f"/api/ladder/user/{other['id']}/achievements", headers=ho).status_code == 200
    assert client.get(f"/api/ladder/user/{other['id']}/achievements", headers=ho).json()["name"] == svc.short_name(svc.get_user(conn, other["id"]))


def test_editor_roundtrip_keeps_condition_and_reward(conn, make_user):
    """10.12: редактор каталога видит условие и награду как объекты (раньше JSON-строка разбиралась
    посимвольно, и сохранение сбрасывало статус на BROKE, а награду теряло)."""
    from fastapi.testclient import TestClient

    from app.api import create_app

    from .test_api import headers
    from .test_features import FakeNotifier
    owner = setup(conn)
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.post("/api/admin/achievements", json={
        "title": "Начало положено", "description": "получил гриндер", "rarity": "common", "icon": "star",
        "condition_type": "status_reached", "condition_params": {"status": "GRINDER"}, "reward": {"lp": 30},
        "idempotency_key": key()}, headers=h)
    assert r.status_code == 200
    ach = r.json()["achievement"]
    assert ach["condition_params"] == {"status": "GRINDER"} and ach["reward"] == {"lp": 30}
    got = client.get("/api/admin/achievements", headers=h).json()["items"][0]
    assert got["condition_params"] == {"status": "GRINDER"}      # редактор откроет GRINDER, не BROKE
    r = client.patch(f"/api/admin/achievements/{ach['id']}", json={"title": "Начало положено!", "idempotency_key": key()}, headers=h)
    a = r.json()["achievement"]
    assert a["condition_params"] == {"status": "GRINDER"} and a["reward"] == {"lp": 30} and a["enabled"]


def test_png_kept_as_document(conn):
    """10.12: PNG/WebP уходят в Telegram документом — send_photo пережимает в JPEG и даёт белый фон."""
    import asyncio
    from types import SimpleNamespace

    from app.notify import Notifier

    class RecBot:
        def __init__(self):
            self.calls = []

        async def send_document(self, chat_id, document, caption=None, parse_mode=None, **kw):
            self.calls.append(("document", document.filename))
            return SimpleNamespace(document=SimpleNamespace(file_id="doc-1"))

        async def send_photo(self, chat_id, photo, caption=None, parse_mode=None, **kw):
            self.calls.append(("photo", photo.filename))
            return SimpleNamespace(photo=[SimpleNamespace(file_id="photo-1")])

    bot = RecBot()
    n = Notifier(bot, conn)
    fid = asyncio.run(n.store_photo(1, b"\x89PNG\r\n\x1a\nxx", "png", "k"))
    assert fid == "doc-1" and bot.calls == [("document", "image.png")]
    fid = asyncio.run(n.store_photo(1, b"\xff\xd8\xffxx", "jpg", "k"))
    assert fid == "photo-1" and bot.calls[-1] == ("photo", "report.jpg")


def test_manual_issue_only_active_employees(conn, make_user):
    """10.12: ручная выдача — только действующие сотрудники; онбординг, скрытые и заблокированные вне пикера."""
    owner = setup(conn)
    ach = mkach(conn, owner, ctype="manual", params={})
    pend = make_user(first="Ждун", approve=False)
    with pytest.raises(svc.ServiceError) as e:
        achievements.create_manual_claim(conn, owner, ach["id"], pend["id"], "тест", key())
    assert e.value.code == "not_active"
    blocked = make_user(first="Блок")
    conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (blocked["id"],))
    with pytest.raises(svc.ServiceError) as e:
        achievements.create_manual_claim(conn, owner, ach["id"], blocked["id"], "тест", key())
    assert e.value.code == "not_active"
    ok = make_user(first="Работ")
    claim, changed = achievements.create_manual_claim(conn, owner, ach["id"], ok["id"], "тест", key())
    assert changed and claim["id"]


def test_icon_replace_changes_url_and_serves_new_bytes(conn, make_user):
    """25.12 (ТЗ «Пешеходы» №4): замена картинки меняет icon_url (версия от file_id) даже в том же
    10-минутном окне подписи; эндпоинт отдаёт новые байты, старая версия — 403, ссылка без версии
    (старые клиенты) работает с коротким кэшем. Выданные достижения видят новую картинку."""
    from fastapi.testclient import TestClient

    from app import media
    from app.api import create_app

    from .test_api import headers
    from .test_features import FakeNotifier
    owner = setup(conn)
    u = make_user()
    ach = mkach(conn, owner)
    fid1 = media.save_local(b"\x89PNG-old", "png")
    fid2 = media.save_local(b"\x89PNG-new", "png")
    a, _ = achievements.update_achievement(conn, owner, ach["id"], {"icon_image": fid1}, key())
    url1 = a["icon_url"]
    assert "&v=" in url1
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    r1 = client.get(url1)
    assert r1.status_code == 200 and r1.content == b"\x89PNG-old"
    assert "immutable" in r1.headers["cache-control"]
    a, _ = achievements.update_achievement(conn, owner, ach["id"], {"icon_image": fid2}, key())
    url2 = a["icon_url"]
    assert url2 != url1                       # то же окно подписи — адрес всё равно другой
    r2 = client.get(url2)
    assert r2.status_code == 200 and r2.content == b"\x89PNG-new"
    assert client.get(url1).status_code == 403  # старая версия больше не отдаётся
    legacy = url2.split("&v=")[0]
    r3 = client.get(legacy)
    assert r3.status_code == 200 and r3.content == b"\x89PNG-new"
    assert "immutable" not in r3.headers["cache-control"]
    # очередь заявок и выданные достижения строят тот же версионированный URL
    conn.execute("UPDATE users SET lp_total = 100 WHERE id = ?", (u["id"],))
    achievements.detect(conn)
    claims = achievements.list_claims(conn, owner)
    assert claims[0]["icon_url"] == url2
    cid = claims[0]["id"]
    achievements.decide_claim(conn, owner, cid, True, None, key())
    assert achievements.user_achievements(conn, u["id"])[0]["icon_url"] == url2
    assert achievements.top5(conn, u["id"])[0]["icon_url"] == url2


def test_long_file_id_not_truncated(conn):
    """25.12 (ТЗ №4): file_id длиннее 200 символов не обрезается — обрезка ломала ссылку на картинку."""
    owner = setup(conn)
    ach = mkach(conn, owner)
    fid = "AgACAgIAAxkBAAI" + "x" * 300
    a, changed = achievements.update_achievement(conn, owner, ach["id"], {"icon_image": fid}, key())
    assert changed and a["icon_image"] == fid
    a2, _ = achievements.create_achievement(conn, owner, {
        "title": "Длинный id", "rarity": "common", "condition_type": "manual", "icon_image": fid}, key())
    assert a2["icon_image"] == fid
