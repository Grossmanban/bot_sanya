"""01.12 LADDER (docs/tz-ladder.md §5, §8): матрица прав. Владелец/админ/тренер/сотрудник с «Управление LP»/
обычный. lp_manage: операции любому, чужая история/профиль закрыты, аннулирование только своих операций;
тумблер выдаёт только владелец; шаблоны и ручной режим — только владелец; статусы решает владелец/админ."""

import pytest

from app import app_settings, ladder, lp
from app import permissions as perms
from app import services as svc

from .test_api import key


def setup(conn, make_user):
    app_settings.update(conn, {"ladder_enabled": True})
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")

    def role(first, r=None, network=None):
        u = make_user(first=first)
        conn.execute("UPDATE users SET role = COALESCE(?, role), network_id = ? WHERE id = ?", (r, network, u["id"]))
        return svc.get_user(conn, u["id"])

    admin = role("Админ", "admin")
    trainer = role("Тренер", "trainer", 1)
    target = role("Цель", None, 1)
    outsider = role("Чужой", None, 2)
    holder = role("Держатель")
    plain = role("Обычный")
    svc.set_grants(conn, owner, holder["id"], {"lp_manage": True}, key())
    holder = svc.get_user(conn, holder["id"])
    return owner, admin, trainer, target, outsider, holder, plain


def tpl(conn):
    return conn.execute("SELECT id FROM lp_templates WHERE title = 'Помощь коллеге'").fetchone()["id"]


def test_operation_rights(conn, make_user):
    owner, admin, trainer, target, outsider, holder, plain = setup(conn, make_user)
    tid = tpl(conn)
    for actor in (owner, admin, trainer, holder):
        _, changed = lp.op(conn, actor, target["id"], "award", tid, None, 10, "x", None, key())
        assert changed
    with pytest.raises(svc.ServiceError) as e:
        lp.op(conn, trainer, outsider["id"], "award", tid, None, 10, "x", None, key())
    assert e.value.code == "forbidden"                       # тренер — только своя сеть
    _, changed = lp.op(conn, holder, outsider["id"], "award", tid, None, 10, "x", None, key())
    assert changed                                           # lp_manage — любому
    with pytest.raises(svc.ServiceError) as e:
        lp.op(conn, plain, target["id"], "award", tid, None, 10, "x", None, key())
    assert e.value.code == "forbidden"


def test_history_visibility(conn, make_user):
    owner, admin, trainer, target, outsider, holder, plain = setup(conn, make_user)
    tid = tpl(conn)
    lp.op(conn, owner, target["id"], "award", tid, None, 10, "x", None, key())
    assert lp.journal(conn, owner, target["id"])["items"]
    assert lp.journal(conn, admin, target["id"])["items"]
    assert lp.journal(conn, trainer, target["id"])["items"]
    for actor in (holder, plain):
        with pytest.raises(svc.ServiceError) as e:
            lp.journal(conn, actor, target["id"])
        assert e.value.code == "forbidden"                   # lp_manage не открывает чужую историю
    assert lp.journal(conn, holder, holder["id"])["stats"]   # своя — можно
    with pytest.raises(svc.ServiceError) as e:
        lp.journal(conn, trainer, outsider["id"])
    assert e.value.code == "forbidden"


def test_annul_rights(conn, make_user):
    owner, admin, trainer, target, outsider, holder, plain = setup(conn, make_user)
    tid = tpl(conn)
    by_owner, _ = lp.op(conn, owner, target["id"], "award", tid, None, 10, "x", None, key())
    with pytest.raises(svc.ServiceError) as e:
        lp.annul(conn, holder, by_owner["id"], None, key())
    assert e.value.code == "forbidden"                       # чужую операцию lp_manage не аннулирует
    by_holder, _ = lp.op(conn, holder, target["id"], "award", tid, None, 10, "x", None, key())
    _, changed = lp.annul(conn, holder, by_holder["id"], None, key())
    assert changed                                           # свою — можно
    by_owner2, _ = lp.op(conn, owner, target["id"], "award", tid, None, 10, "x", None, key())
    _, changed = lp.annul(conn, trainer, by_owner2["id"], None, key())
    assert changed                                           # тренер — операция его подопечного
    out_tx, _ = lp.op(conn, owner, outsider["id"], "award", tid, None, 10, "x", None, key())
    with pytest.raises(svc.ServiceError) as e:
        lp.annul(conn, trainer, out_tx["id"], None, key())
    assert e.value.code == "forbidden"


def test_status_templates_manual_rights(conn, make_user):
    owner, admin, trainer, target, outsider, holder, plain = setup(conn, make_user)
    rid = conn.execute(
        """INSERT INTO ladder_recommendations (user_id, kind, target_status, weeks, lp_at_creation, created_at)
           VALUES (?, 'promote', 'GRINDER', '[]', 0, 't')""", (target["id"],)).lastrowid
    ladder.manual_lp(conn, owner, target["id"], 250, None, key())
    for actor in (trainer, holder, plain):
        with pytest.raises(svc.ServiceError):
            ladder.decide_recommendation(conn, actor, rid, True, None, None, key())
    _, _, changed = ladder.decide_recommendation(conn, admin, rid, True, None, None, key())
    assert changed
    for actor in (admin, holder, trainer):
        with pytest.raises(svc.ServiceError) as e:
            lp.create_template(conn, actor, {"kind": "award", "title": "X", "min": 10, "max": 20}, key())
        assert e.value.code == "owner_only"
        with pytest.raises(svc.ServiceError) as e:
            ladder.manual_status(conn, actor, target["id"], "PRIME", None, key())
        assert e.value.code == "owner_only"
    tpl, changed = lp.create_template(conn, owner, {"kind": "award", "title": "X", "min": 10, "max": 20}, key())
    assert changed


def test_lp_manage_grant_owner_only(conn, make_user):
    owner, admin, trainer, target, outsider, holder, plain = setup(conn, make_user)
    with pytest.raises(svc.ServiceError) as e:
        svc.set_grants(conn, admin, plain["id"], {"lp_manage": True}, key())
    assert e.value.code == "owner_only"
    _, grants, changed = svc.set_grants(conn, owner, plain["id"], {"lp_manage": True}, key())
    assert changed and "lp_manage" in grants
    assert perms.has_grant(svc.get_user(conn, plain["id"]), "lp_manage")
    assert not perms.can(svc.get_user(conn, plain["id"]), "lp", target)  # грант не открывает историю/профили
