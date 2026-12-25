"""18.12 (ТЗ онбординга, этап 6): приоритеты и фильтры. Рейтинг кандидата 0–100 с весами решения владельца от 18.12 —
опыт работы (до 40, +10 за «Продажи»), общение (до 20), удобные дни (до 25), время ожидания (до 15); пояснение «почему
выше» — те же слагаемые с баллами, в сумме — рейтинг; считается при показе и нигде не хранится; порядок списков (⭐
выше рейтинга, при равном рейтинге в мастере — новее, среди ответивших — кто раньше ответил); фильтр «опыт в продажах»
предлагается, только пока категория есть в списке направлений; что приходят на экраны онбординга, мастера и карточки
волны. Сама раскладка и фильтры на экране — общий модуль фронтенда (training/candidate-filters), здесь — его данные.

Часы: время ожидания считается по часам сервиса (conftest замораживает их на полдень), анкеты штампуются ими же."""

import json
from datetime import timedelta

from fastapi.testclient import TestClient

from app import rating, recruiting, waves
from app import services as svc
from app.api import create_app

from .test_api import headers, key
from .test_features import FakeNotifier
from .test_questionnaire_experience import new_candidate
from .test_recruiting import FORM
from .test_training_waves import TUE, tg_of


def aged(conn, app, days: int = 0, hours: int = 0, **columns) -> dict:
    """The questionnaire as if sent so long ago; the other columns — as given. Returns the fresh row."""
    marks = ", ".join(f"{k} = ?" for k in columns)
    sent = (svc.now_local() - timedelta(days=days, hours=hours)).isoformat(timespec="seconds")
    conn.execute(f"UPDATE applications SET created_at = ?{', ' + marks if marks else ''} WHERE id = ?",
                 (sent, *columns.values(), app["id"]))
    return recruiting.get(conn, app["id"])


def sheet(**over) -> dict:
    """A questionnaire row as the table keeps it — for the tables of points."""
    return {"id": 1, "status": "new", "exp_kind": "none", "exp_people": None, "communication": 1,
            "training_days": "[1]", "created_at": svc.now_local().isoformat(), **over}


def pts(r: dict) -> dict[str, tuple[str, int]]:
    return {p["key"]: (p["title"], p["points"]) for p in r["parts"]}


def test_the_weights_are_the_decision_and_the_explanation_adds_up(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    now = svc.now_local()
    # experience: never worked 0, without people 10, with people 25, both 30; «Продажи» among the directions — +10
    for kind, points in (("none", 0), ("no_people", 10), ("people", 25), ("both", 30)):
        assert pts(rating.rate(sheet(exp_kind=kind), now))["experience"] == (rating.EXPERIENCE[kind][1], points)
    assert pts(rating.rate(sheet(exp_kind="people", exp_people='["Продажи", "Промоутер"]'), now))["sales"] == ("Продажи", 10)
    assert "sales" in pts(rating.rate(sheet(exp_kind="people", exp_people='[" продажи "]'), now))  # the name is not case-sensitive
    assert "sales" not in pts(rating.rate(sheet(exp_kind="people", exp_people='["Продажа"]'), now))  # another direction
    assert pts(rating.rate(sheet(exp_kind=None), now))["experience"] == ("Опыт не заполнен", 0)  # older than 18.12
    # communication: the self-assessment times two, at most 20
    assert pts(rating.rate(sheet(communication=8), now))["communication"] == ("Общение 8/10", 16)
    assert pts(rating.rate(sheet(communication=10), now))["communication"][1] == 20
    # convenient days: one ≈ 4, seven = 25, proportionally
    days = [pts(rating.rate(sheet(training_days=json.dumps(list(range(n)))), now))["days"] for n in range(1, 8)]
    assert days == [("1 день", 4), ("2 дня", 7), ("3 дня", 11), ("4 дня", 14), ("5 дней", 18), ("6 дней", 21), ("7 дней", 25)]
    # waiting: 3 for a day, at most 15 — from five days; only while the candidate is waiting
    for n, wait in ((0, ("Ждёт 30 мин", 0)), (1, ("Ждёт 1 день", 3)), (2, ("Ждёт 2 дня", 6)), (4, ("Ждёт 4 дня", 12)),
                    (5, ("Ждёт 5 дней", 15)), (9, ("Ждёт 9 дней", 15))):
        r = rating.rate(sheet(created_at=(now - timedelta(days=n, minutes=30)).isoformat()), now)
        assert pts(r)["waiting"] == wait and r["hours"] == n * 24 + 0.5, n
    gone = rating.rate(sheet(status="done", created_at=(now - timedelta(days=30)).isoformat()), now)
    assert (pts(gone)["waiting"], gone["hours"], gone["score"]) == (("В онбординге не ждёт", 0), 0.0, 6)
    # the ceiling: everything at the top — 100, and the parts add up to the score
    top = rating.rate(sheet(exp_kind="both", exp_people='["Продажи"]', communication=10, training_days="[0,1,2,3,4,5,6]",
                            created_at=(now - timedelta(days=30)).isoformat()), now)
    assert top["score"] == 100 and sum(p["points"] for p in top["parts"]) == 100

    # real questionnaires — the card carries the rating with its explanation
    best = aged(conn, new_candidate(conn, make_user, 7300, exp_kind="both", exp_sphere="кофейня", exp_people=["Продажи"],
                                    communication=10, training_days=list(range(7))), days=6)
    strong = aged(conn, new_candidate(conn, make_user, 7301, exp_kind="people", exp_people=["Продажи", "Промоутер"],
                                      communication=8, training_days=[0, 1, 2]), days=2)
    quiet = aged(conn, new_candidate(conn, make_user, 7302, exp_kind="no_people", exp_sphere="кофейня", communication=5,
                                     training_days=[1]), days=10)
    fresh = aged(conn, new_candidate(conn, make_user, 7303, exp_kind="none", communication=10, training_days=list(range(7))), hours=1)
    r = recruiting.view(conn, strong)["rating"]
    assert r["score"] == 68 and r["hours"] == 48.0
    assert [(p["key"], p["title"], p["points"]) for p in r["parts"]] == [
        ("experience", "Опыт с людьми", 25), ("sales", "Продажи", 10), ("communication", "Общение 8/10", 16),
        ("days", "3 дня", 11), ("waiting", "Ждёт 2 дня", 6)]
    assert recruiting.view(conn, best)["rating"]["score"] == 100
    assert recruiting.view(conn, fresh)["rating"]["score"] == 45
    assert pts(recruiting.view(conn, fresh)["rating"])["waiting"] == ("Ждёт 1 час", 0)
    assert pts(recruiting.view(conn, quiet)["rating"]) == {
        "experience": ("Опыт без общения с людьми", 10), "communication": ("Общение 5/10", 10), "days": ("1 день", 4),
        "waiting": ("Ждёт 10 дней", 15)}


def test_the_lists_go_by_the_rating_and_anyone_can_be_taken(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    star = new_candidate(conn, make_user, 7400, exp_kind="none", communication=1, training_days=[1])
    recruiting.set_priority(conn, owner, star["id"], True, key())
    strong = new_candidate(conn, make_user, 7401, exp_kind="people", exp_people=["Продажи", "Промоутер"], communication=8,
                           training_days=[0, 1, 2])
    quiet = new_candidate(conn, make_user, 7402, exp_kind="no_people", exp_sphere="кофейня", communication=5, training_days=[1])
    fresh = new_candidate(conn, make_user, 7403, exp_kind="none", communication=10, training_days=list(range(7)))
    twin1, twin2 = new_candidate(conn, make_user, 7404), new_candidate(conn, make_user, 7405)  # no experience block — equal
    score = {star["id"]: 6, strong["id"]: 62, fresh["id"]: 45, quiet["id"]: 24, twin1["id"]: 23, twin2["id"]: 23}
    # the wizard: the ⭐ first — above the rating — then by the rating, an equal one — the newer; each with the explanation
    material = waves.wizard(conn, TUE)
    assert [c["id"] for c in material["candidates"]] == [star["id"], strong["id"], fresh["id"], quiet["id"], twin2["id"], twin1["id"]]
    assert [c["rating"]["score"] for c in material["candidates"]] == [6, 62, 45, 24, 23, 23]
    assert material["candidates"][0]["rating"]["parts"][0]["title"] == "Не работал" and material["sales"] is True
    # the onboarding screen: the same rating on every card; whether the filter «опыт в продажах» is offered
    board = client.get("/api/admin/onboarding?tab=new", headers=headers(999)).json()
    assert board["sales"] is True and {a["id"]: a["rating"]["score"] for a in board["items"]} == score

    # the answers list: by the rating (the ⭐ first), an equal one — who answered earlier
    wave, _, _ = waves.create(conn, owner, TUE, "12:00", "Азия", list(score), [], key())
    inv = {r["application_id"]: r["id"] for r in conn.execute(
        "SELECT id, application_id FROM training_invitations WHERE wave_id = ?", (wave["id"],))}
    for app in (quiet, star, twin1, twin2, strong, fresh):  # all «now»: the order of the presses is the order of the answers
        waves.answer(conn, tg_of(conn, app), inv[app["id"]], True)
    got = client.get(f"/api/admin/training-waves/{wave['id']}", headers=headers(999)).json()
    assert [i["application_id"] for i in got["can"]] == [star["id"], strong["id"], fresh["id"], quiet["id"], twin1["id"], twin2["id"]]
    assert [i["rating"]["score"] for i in got["can"]] == [6, 62, 45, 24, 23, 23] and all(i["answered_at"] for i in got["can"])
    # the rating decides nothing: the weakest can be invited too
    small, chosen, created = waves.create(conn, owner, TUE, None, None, [star["id"], quiet["id"]], [], key())
    assert created and chosen == [star["id"], quiet["id"]] and small["counts"]["total"] == 2

    # counted when shown, stored nowhere: the questionnaire changed — the rating and the order changed with it
    assert conn.execute("SELECT COUNT(*) FROM pragma_table_info('applications') WHERE name LIKE '%rating%'").fetchone()[0] == 0
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 101
    recruiting.update(conn, {"id": tg_of(conn, twin1)},
                      {**FORM, "exp_kind": "both", "exp_sphere": "кофейня", "exp_people": ["Продажи"], "communication": 9})
    assert recruiting.view(conn, recruiting.get(conn, twin1["id"]))["rating"]["score"] == 30 + 10 + 18 + 7
    assert [c["id"] for c in waves.wizard(conn, TUE)["candidates"]] == [star["id"], twin1["id"], strong["id"], fresh["id"], quiet["id"], twin2["id"]]


def test_the_sales_filter_follows_the_list_of_directions(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    owner = headers(999)
    client.get("/api/me", headers=owner)
    seller = new_candidate(conn, make_user, 7500, exp_kind="people", exp_people=["Продажи"])
    assert recruiting.view(conn, seller)["rating"]["score"] == 25 + 10 + 16 + 7
    assert waves.wizard(conn, TUE)["sales"] is True
    assert client.get("/api/admin/onboarding?tab=new", headers=owner).json()["sales"] is True
    # the owner removes the category from the list: the filter is not offered any more; the experience of those who
    # named it before keeps its points
    r = client.patch("/api/admin/settings", json={"experience_directions": ["Промоутер", "Обзвон по телефону"]}, headers=owner)
    assert r.status_code == 200, r.text
    assert recruiting.directions(conn) == ["Промоутер", "Обзвон по телефону"]
    assert waves.wizard(conn, TUE)["sales"] is False
    assert client.get("/api/admin/onboarding?tab=new", headers=owner).json()["sales"] is False
    assert recruiting.view(conn, seller)["rating"]["score"] == 58
    assert rating.sales_offered(["Промоутер", " ПРОДАЖИ "]) is True and rating.sales_offered(["Промоутер"]) is False
