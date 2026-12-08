"""01.12 LADDER (docs/tz-ladder.md §15): достижения — каталог только владельца, автоопределение условия +
ручное подтверждение, одноразовость, награда LP как ручная операция, секретные, пересчёт при смене условий
(выданные сохраняются), топ-5 редких в лидерборде, ручная выдача."""

import pytest

from app import achievements, app_settings, ladder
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
