"""18.11: «Заполнить по фото» — parsing the model's reply, matching names to the team, the route."""

import json

import pytest

from app import networks, ocr
from app import services as svc

from .test_rates import WEEK, did, person  # noqa: F401 — re-exported helpers
from .test_payouts_manual import Http, world

# a minimal valid PNG (1×1) — the endpoint sniffs the image before asking the model
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c626001"
    "000000ffff03000006000557bfabd40000000049454e44ae426082"
)


def fake_reply(rows, extra=""):
    return "Вот ведомость:\n```json\n" + json.dumps(rows, ensure_ascii=False) + "\n```" + extra


def test_parse_report_cleans_the_model_reply():
    reply = fake_reply([
        {"name": "Петров И.", "amount": "4 950"},
        {"name": "Петрова  Вера", "amount": 1200.50},
        {"name": "Тренерские (Петрова)", "amount": 3000},
        {"name": "Итого", "amount": 99999},
        {"name": "", "amount": 100},
        {"name": "Без суммы", "amount": "—"},
    ], "\nЕсли что-то непонятно — напишите.")
    rows, dropped = ocr.parse_report(reply)
    # 12.12: a row whose sum the model couldn't read stays in the dialog (the owner types it) instead of vanishing
    assert [(r["name"], r["amount"]) for r in rows] == [("Петров И.", 4950), ("Петрова Вера", 1200), ("Без суммы", 0)]
    assert [r["no_amount"] for r in rows] == [False, False, True]
    assert dropped == ["Тренерские (Петрова)", "Итого"]  # «тренерские» and totals never reach the wizard
    with pytest.raises(svc.ServiceError) as e:
        ocr.parse_report("модель сходила с ума, массива нет")
    assert e.value.code == "ocr_no_json"
    with pytest.raises(svc.ServiceError) as e:
        ocr.parse_report('[{"name": "Иван Петров", "amount": 1200}, {"name": "Вера Петр')  # the reply was cut off
    assert e.value.code == "ocr_bad_json"
    with pytest.raises(svc.ServiceError) as e:
        ocr.parse_report('[{"name": "", "amount": 100}]')
    assert e.value.code == "ocr_empty"  # no person at all


def test_a_table_written_in_parts_is_taken_whole():
    """12.12 (хотфикс владельца: «подставило 9 из 13»): the reply is a join of the model's text parts — a table
    that came in two arrays is read as one, in order; the bottom rows are no longer lost."""
    reply = ("Вот первая часть:\n```json\n" + json.dumps([{"name": "Павлова Софья", "amount": "4200"}], ensure_ascii=False)
             + "\n```\nи остальное:\n" + json.dumps([{"name": "Смирнов Кирилл", "amount": "11880"},
                                                        {"name": "Федорова Милана", "amount": None}], ensure_ascii=False))
    rows, dropped = ocr.parse_report(reply)
    assert [(r["name"], r["amount"], r["no_amount"]) for r in rows] == [
        ("Павлова Софья", 4200, False), ("Смирнов Кирилл", 11880, False), ("Федорова Милана", 0, True)]
    assert dropped == []


def test_the_answer_is_taken_only_when_the_model_has_finished(monkeypatch):
    """12.12: an unfinished assistant message (no time.completed) and a text that is still changing are not
    taken — the table used to be caught after its first part. 18.12: the message list is the bare list of
    opencode ≥ 1.19 ({info, parts}), still read through the old {data: [...]} wrapper."""
    import asyncio
    from types import SimpleNamespace

    calls = []

    def assistant(text, done=True):
        return {"info": {"role": "assistant", "time": {"created": 1, "completed": 2 if done else None}},
                "parts": [{"type": "text", "text": text}]}

    async def fake_oc_request(method, path, body=None, timeout=None):
        calls.append(path)
        if (method, path) == ("POST", "/session"):
            return 200, {"id": "ses_1"}
        if path.endswith("/prompt_async"):
            return 204, None
        if path.endswith("/message"):
            n = len([c for c in calls if c.endswith("/message")])
            if n == 1:  # the first part is ready, the second is still being written
                return 200, {"data": [assistant(fake_reply([{"name": "A A", "amount": 1}]), done=True),
                                      assistant('[{"name": "B B", "amount": 2', done=False)]}
            if n == 2:  # both are ready — the text is not trusted until it stays the same
                return 200, {"data": [assistant(fake_reply([{"name": "A A", "amount": 1}])),
                                      assistant(fake_reply([{"name": "B B", "amount": 2}]))]}
            return 200, {"data": [assistant(fake_reply([{"name": "A A", "amount": 1}])),
                                  assistant(fake_reply([{"name": "B B", "amount": 2}]))]}
        return 200, {}

    monkeypatch.setattr(ocr, "_oc_request", fake_oc_request)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="http://opencode.local",
                                                         ocr_model="opencode/vision", ocr_api_key="opencode:secret"))
    monkeypatch.setattr(ocr, "POLL_EVERY", 0)
    rows, _ = ocr.parse_report(asyncio.run(ocr._ask(b"png-bytes", "image/png")))
    assert [(r["name"], r["amount"]) for r in rows] == [("A A", 1), ("B B", 2)]
    assert len([c for c in calls if c.endswith("/message")]) == 4  # not at once: twice after the model finished


def test_matching_survives_reorder_initials_and_typos(conn, make_user):
    # world(): Вера Петрова (trainer), Иван Петров, Петя Петров — one surname, matching must tell them apart
    owner, north, vera, ivan, petya = world(conn, make_user)
    rows = [{"name": "Петров И", "amount": 100},     # фамилия + инициал
            {"name": "Иван Петров", "amount": 200},   # как в системе (имя первым)
            {"name": "петя петров", "amount": 300},   # регистр неважен
            {"name": "Петров П", "amount": 400},      # инициал Пети, не Ивана
            {"name": "Нетякин Кто", "amount": 500}]   # такого человека нет
    out = {r["text"]: r for r in ocr.match_rows(conn, rows, north["id"])}
    assert out["Петров И"]["matched"] and out["Петров И"]["user_id"] == ivan["id"]
    assert out["Иван Петров"]["user_id"] == ivan["id"]
    assert out["петя петров"]["user_id"] == petya["id"]
    assert out["Петров П"]["user_id"] == petya["id"]
    assert out["Нетякин Кто"]["matched"] is False and out["Нетякин Кто"]["user_id"] is None
    assert 0 < len(out["Нетякин Кто"]["alternatives"]) <= 2  # a picker with close candidates
    # the network fence: a person of another network is not among the candidates at all
    other = person(conn, make_user, "Чужая")
    south = networks.create(conn, owner, "Юг", svc.new_key())
    networks.set_member(conn, owner, other["id"], south["id"], svc.new_key())
    stranger = ocr.match_rows(conn, [{"name": "Чужая Петрова", "amount": 1}], north["id"])[0]
    assert stranger["matched"] is False


def test_close_but_wrong_names_never_match(conn, make_user):
    """The real photo's traps: «Ливанов Александр» is NOT «Александр Иванов», «Лавренова Анастасия» is
    NOT «Анастасия Дунаева» — the surname leads, from its first letter. A typo'd surname still matches."""
    ivanov = make_user(first="Александр", last="Иванов")
    dunaeva = make_user(first="Анастасия", last="Дунаева")
    ek = make_user(first="Екатерина", last="Бокусова")
    smirnovs = [make_user(first="Андрей", last="Смирнов"), make_user(first="Кирилл", last="Смирнов")]
    fake = [dict(u) for u in (ivanov, dunaeva, ek, *smirnovs)]
    rows = [{"name": "Ливанов Александр", "amount": 1}, {"name": "Лавренова Анастасия", "amount": 1},
            {"name": "Боксусова Екатерина", "amount": 1}, {"name": "Смирнов Андрей", "amount": 1},
            {"name": "Смирнов", "amount": 1}]
    class FakeConn:  # match_rows only needs list_users
        def execute(self, *a, **k):
            class R:
                def fetchall(self):
                    return fake
            return R()
    out = {r["text"]: r for r in ocr.match_rows(FakeConn(), rows, None)}
    assert out["Ливанов Александр"]["matched"] is False        # not Иванов
    assert out["Лавренова Анастасия"]["matched"] is False      # not Дунаева
    assert out["Боксусова Екатерина"]["matched"] and out["Боксусова Екатерина"]["user_id"] == ek["id"]  # typo ok
    assert out["Смирнов Андрей"]["user_id"] == smirnovs[0]["id"]
    assert out["Смирнов"]["matched"] is False                  # ambiguous: two Смирновs


def test_differently_spelled_surname_is_found_by_the_first_name(conn, make_user):
    """12.12 (хотфикс владельца): в ведомости «Галупина Василиса», в системе «Василиса Галиуллина». Строка оставалась
    «не сопоставлено» — 82 шт. команды не доходили тренеру. Та же первая буква фамилии и точное полное имя
    узнают человека; пара помечается, владелец её видит. Инициала и чужого имени для этого мало."""
    vasilisa = make_user(first="Василиса", last="Галиуллина")
    rows = [{"name": "Галупина Василиса", "amount": 9840}, {"name": "Галупина В.", "amount": 1},
            {"name": "Василиса Галупина", "amount": 1}, {"name": "Воронцев Вячеслав", "amount": 720}]
    out = {r["text"]: r for r in ocr.match_rows(conn, rows, None)}
    found = out["Галупина Василиса"]
    assert found["matched"] and found["user_id"] == vasilisa["id"] and found["by_name"] is True
    assert out["Василиса Галупина"]["user_id"] == vasilisa["id"] and out["Василиса Галупина"]["by_name"] is True
    assert out["Галупина В."]["matched"] is False        # an initial doesn't carry a different surname
    assert out["Воронцев Вячеслав"]["matched"] is False  # no such first name in the team
    exact = ocr.match_rows(conn, [{"name": "Галиуллина Василиса", "amount": 1}], None)[0]
    assert exact["matched"] and exact.get("by_name") is False  # the usual exact match carries no flag


def test_the_first_name_never_pulls_another_surname(conn, make_user):
    """The loosened rule keeps the surname's first letter: «Ильичев Никита» (another team) is not the team's only
    Никита Панов; «Смирнов Андрей» is not «Андрей Панов» next to «Смирнов Кирилл»."""
    make_user(first="Никита", last="Панов")
    make_user(first="Андрей", last="Панов")
    make_user(first="Кирилл", last="Смирнов")
    rows = [{"name": "Ильичев Никита", "amount": 1}, {"name": "Смирнов Андрей", "amount": 1},
            {"name": "Ливанов Александр", "amount": 1}]
    out = {r["text"]: r for r in ocr.match_rows(conn, rows, None)}
    assert all(r["matched"] is False for r in out.values())


def test_two_people_fit_by_the_first_name_the_owner_picks(conn, make_user):
    first = make_user(first="Василиса", last="Галиуллина")
    second = make_user(first="Василиса", last="Галиулина")
    [row] = ocr.match_rows(conn, [{"name": "Галупина Василиса", "amount": 1}], None)
    assert row["matched"] is False and row["user_id"] is None and row["by_name"] is False
    assert {a["user_id"] for a in row["alternatives"]} == {first["id"], second["id"]}


def test_the_route_requires_configuration_and_parses(conn, make_user, monkeypatch):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)
    client = Http(conn)
    # not configured → a clear 409; the button stays hidden in the app
    r = client.post_raw(f"/api/admin/payouts/parse-photo?network_id={north['id']}", 999, PNG)
    assert r.status_code == 409 and r.json()["code"] == "ocr_not_configured"
    monkeypatch.setattr(ocr, "configured", lambda: True)

    async def fake_ask(data, mime):
        return fake_reply([{"name": "Иван Петров", "amount": "1 200"}, {"name": "тренерские", "amount": 5}])

    monkeypatch.setattr(ocr, "_ask", fake_ask)
    r = client.post_raw(f"/api/admin/payouts/parse-photo?network_id={north['id']}", 999, PNG)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rows"][0]["user_id"] == ivan["id"] and body["rows"][0]["amount"] == 1200
    assert body["dropped"] == ["тренерские"]
    # a trainer can't call it; garbage instead of an image is rejected before the model
    assert client.post_raw("/api/admin/payouts/parse-photo", vera["telegram_id"], PNG).status_code == 403
    assert client.post_raw("/api/admin/payouts/parse-photo", 999, b"not-an-image").status_code == 415


def test_opencode_transport_makes_a_session_polls_and_cleans_up(monkeypatch):
    """18.12: the bridge is a current `opencode serve` — the routes OpenCode's own terminal UI uses: a session with
    every permission denied → one `prompt_async` with the model, the photo as a file part and the tools off → poll →
    delete. The reply comes in the flat {type, content} shape of 1.0.x here — both shapes are read."""
    import asyncio
    from types import SimpleNamespace

    calls = []

    async def fake_oc_request(method, path, body=None, timeout=None):
        calls.append((method, path, body))
        if (method, path) == ("POST", "/session"):
            assert body["title"] and body["permission"] == [{"permission": "*", "pattern": "*", "action": "deny"}]
            return 200, {"id": "ses_1", "title": body["title"]}
        if path.endswith("/prompt_async"):
            assert body["model"] == {"providerID": "opencode", "modelID": "nemotron-vl"}
            text, photo = body["parts"]
            assert text["type"] == "text" and "Фамилия" in text["text"]  # the strict JSON prompt goes as is
            assert photo["type"] == "file" and photo["mime"] == "image/png" and photo["filename"] == "photo.png"
            assert photo["url"].startswith("data:image/png;base64,")
            assert body["tools"] and not any(body["tools"].values()) and body["system"]
            return 204, None
        if path.endswith("/message"):
            if len([c for c in calls if c[1].endswith("/message")]) == 1:  # the first poll: nothing yet
                return 200, [{"info": {"id": "msg_1", "role": "user", "time": {"created": 1, "completed": 1}},
                              "parts": [{"type": "text", "text": "вопрос"},
                                        {"type": "file", "mime": "image/png", "url": "data:…"}]}]
            return 200, [
                {"type": "model-switched", "model": {"id": "nemotron-vl", "providerID": "opencode"}},
                {"type": "assistant", "content": [
                    {"type": "reasoning", "text": "думает…"},
                    {"type": "text", "text": fake_reply([{"name": "X Y", "amount": 1}])}]}]
        return 200, {}

    monkeypatch.setattr(ocr, "_oc_request", fake_oc_request)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="http://opencode.local",
                                                         ocr_model="opencode/nemotron-vl", ocr_api_key="opencode:secret"))
    monkeypatch.setattr(ocr, "POLL_EVERY", 0)

    text = asyncio.run(ocr._ask(b"png-bytes", "image/png"))
    rows, dropped = ocr.parse_report(text)
    assert rows == [{"name": "X Y", "amount": 1, "no_amount": False}] and dropped == []
    ops = [(m, p) for m, p, _ in calls]
    assert ops[0] == ("POST", "/session")
    assert ops[-2:] == [("POST", "/session/ses_1/abort"), ("DELETE", "/session/ses_1")]
    assert ("POST", "/session/ses_1/prompt_async") in ops
    assert not [p for _, p in ops if p.endswith("/model")]  # the model travels with the prompt


def test_a_refused_model_is_reported_at_once_and_the_session_is_deleted(monkeypatch):
    """18.12: opencode marks the assistant message with the provider's error («This model is not available in your
    country»). Such an answer never comes — it is reported at once, not waited out to the timeout."""
    import asyncio
    from types import SimpleNamespace

    calls = []

    async def fake_oc_request(method, path, body=None, timeout=None):
        calls.append((method, path))
        if (method, path) == ("POST", "/session"):
            return 200, {"id": "ses_1"}
        if path.endswith("/message"):
            return 200, [{"info": {"role": "assistant", "time": {"created": 1, "completed": 2}, "error": {
                "name": "APIError", "data": {"message": "This model is not available in your country"}}}, "parts": []}]
        return 204, None

    monkeypatch.setattr(ocr, "_oc_request", fake_oc_request)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="http://opencode.local",
                                                         ocr_model="opencode/x", ocr_api_key="opencode:secret"))
    monkeypatch.setattr(ocr, "POLL_EVERY", 0)
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ocr._ask(b"png-bytes", "image/png"))
    assert e.value.code == "ocr_error" and "APIError: This model is not available in your country" in e.value.message
    assert len([p for _, p in calls if p.endswith("/message")]) == 1
    assert ("DELETE", "/session/ses_1") == calls[-1]


def test_exhausted_free_usage_is_reported_at_once(monkeypatch):
    """18.12: OpenCode's free models have a usage limit. The bridge keeps retrying on its own (its next attempt comes
    tens of minutes later) and only the session status tells why — the owner gets the reason and the earliest time
    instead of two minutes of silence."""
    import asyncio
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    calls = []

    async def fake_oc_request(method, path, body=None, timeout=None):
        calls.append((method, path))
        if (method, path) == ("POST", "/session"):
            return 200, {"id": "ses_1"}
        if path == "/session/status":
            return 200, {"ses_1": {"type": "retry", "attempt": 1, "message": "Free usage exceeded, subscribe to Go",
                                   "action": {"reason": "free_tier_limit", "provider": "opencode"},
                                   "next": 1797465600000}}  # 2026-12-17 00:00 UTC = 03:00 in Moscow
        if path.endswith("/message"):
            return 200, [{"info": {"role": "assistant", "time": {"created": 1}}, "parts": []}]  # started, never finishes
        return 204, None

    monkeypatch.setattr(ocr, "_oc_request", fake_oc_request)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="http://opencode.local",
                                                         ocr_model="opencode/x", ocr_api_key="opencode:secret",
                                                         tz=ZoneInfo("Europe/Moscow")))
    monkeypatch.setattr(ocr, "POLL_EVERY", 0)
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ocr._ask(b"jpeg-bytes", "image/jpeg"))
    assert e.value.code == "ocr_limit" and e.value.status == 429
    assert e.value.message.startswith("Лимит бесплатных моделей OpenCode исчерпан") and "03:00" in e.value.message
    assert e.value.data == {"until": 1797465600.0}
    assert len([p for _, p in calls if p.endswith("/message")]) == 1
    assert calls[-2:] == [("POST", "/session/ses_1/abort"), ("DELETE", "/session/ses_1")]  # stopped, then removed


def test_the_next_model_is_tried_when_the_first_one_refuses(monkeypatch):
    """18.12 (вопрос владельца: «если одна на кд или не отвечает — переключиться на другую»): OCR_MODEL lists several
    models. One that is gone from the free tier or locked to a region refuses at once — the next one answers, both
    sessions are cleaned up, and the whole chain still fits into the timeout the app gives the photo."""
    import asyncio
    from types import SimpleNamespace

    calls, asked = [], {}

    async def fake_oc_request(method, path, body=None, timeout=None):
        calls.append((method, path, timeout))
        if (method, path) == ("POST", "/session"):
            sid = f"ses_{len(asked) + 1}"
            asked[sid] = None
            return 200, {"id": sid}
        sid = path.split("/")[2]
        if path.endswith("/prompt_async"):
            asked[sid] = body["model"]["modelID"]
            return 204, None
        if path.endswith("/message"):
            if asked[sid] == "gone-free":
                return 200, [{"info": {"role": "assistant", "time": {"created": 1, "completed": 2}, "error": {
                    "name": "APIError", "data": {"message": "Model is unavailable"}}}, "parts": []}]
            return 200, [{"info": {"role": "assistant", "time": {"created": 1, "completed": 2}},
                          "parts": [{"type": "text", "text": fake_reply([{"name": "X Y", "amount": 7}])}]}]
        return 204, None

    monkeypatch.setattr(ocr, "_oc_request", fake_oc_request)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="http://opencode.local",
                                                         ocr_model="opencode/gone-free, opencode/spare-one",
                                                         ocr_api_key="opencode:secret"))
    monkeypatch.setattr(ocr, "POLL_EVERY", 0)
    rows, _ = ocr.parse_report(asyncio.run(ocr._ask(b"png-bytes", "image/png")))
    assert rows == [{"name": "X Y", "amount": 7, "no_amount": False}]
    assert list(asked.values()) == ["gone-free", "spare-one"]
    ops = [(m, p) for m, p, _ in calls]
    assert ops[0] == ("POST", "/session") and ("DELETE", "/session/ses_1") in ops
    assert ops[-2:] == [("POST", "/session/ses_2/abort"), ("DELETE", "/session/ses_2")]
    assert all(t <= 60 for _, p, t in calls if p.endswith("/message"))  # two models share the 120 s


def test_one_free_limit_for_the_whole_chain(monkeypatch):
    """18.12: OpenCode's free usage limit is one for all free models (checked: six refuse together) — the next
    model is not even asked once the limit answered: it would refuse the same way, and an attempt during the
    lock only pushes it further. The error carries the moment the bridge plans its next attempt."""
    import asyncio
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo

    calls = []

    async def fake_oc_request(method, path, body=None, timeout=None):
        calls.append((method, path))
        if (method, path) == ("POST", "/session"):
            return 200, {"id": f"ses_{len([c for c in calls if c == ('POST', '/session')])}"}
        if path == "/session/status":
            return 200, {f"ses_{n}": {"type": "retry", "action": {"reason": "free_tier_limit"}, "next": 1797465600000}
                         for n in (1, 2, 3)}
        if path.endswith("/message"):
            return 200, [{"info": {"role": "assistant", "time": {"created": 1}}, "parts": []}]
        return 204, None

    monkeypatch.setattr(ocr, "_oc_request", fake_oc_request)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="http://opencode.local",
                                                         ocr_model="opencode/a, opencode/b,opencode/c",
                                                         ocr_api_key="opencode:secret", tz=ZoneInfo("UTC")))
    monkeypatch.setattr(ocr, "POLL_EVERY", 0)
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ocr._ask(b"png-bytes", "image/png"))
    assert e.value.code == "ocr_limit" and e.value.status == 429
    assert e.value.message.startswith("Лимит бесплатных моделей OpenCode исчерпан")
    assert e.value.data == {"until": 1797465600.0}  # 2026-12-17 00:00 UTC — the pause lasts exactly that long
    assert len([c for c in calls if c == ("POST", "/session")]) == 1  # the limit is the same for all — nobody else is asked
    assert calls[-2:] == [("POST", "/session/ses_1/abort"), ("DELETE", "/session/ses_1")]


def test_a_dead_bridge_is_not_tried_model_by_model(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    calls = []

    async def fake_oc_request(method, path, body=None, timeout=None):
        calls.append((method, path))
        raise svc.ServiceError("Сервер opencode недоступен", 502, "ocr_unreachable")

    monkeypatch.setattr(ocr, "_oc_request", fake_oc_request)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="http://opencode.local",
                                                         ocr_model="opencode/a, opencode/b", ocr_api_key=""))
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ocr._ask(b"png-bytes", "image/png"))
    assert e.value.code == "ocr_unreachable" and calls == [("POST", "/session")]


def test_the_chain_shares_the_timeout_and_names_every_model_that_failed(monkeypatch):
    """One model gets the whole TIMEOUT; a chain splits it (keeping 10 s for the round trip). When the models fail
    differently without the limit, the owner sees every reason; the free limit ends the chain at once — it is the
    one they can act on."""
    import asyncio
    from types import SimpleNamespace

    seen, second_says = [], {"text": "Лимит бесплатных моделей OpenCode исчерпан", "status": 429, "code": "ocr_limit"}

    async def fake_ask(data, mime, prompt, model, budget):
        seen.append((model, round(budget)))
        if model == "opencode/first":
            raise svc.ServiceError("Модель не ответила за отведённое время — попробуйте ещё раз", 504, "ocr_timeout")
        raise svc.ServiceError(second_says["text"], second_says["status"], second_says["code"])

    monkeypatch.setattr(ocr, "_ask_opencode", fake_ask)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="http://opencode.local",
                                                         ocr_model="opencode/first, opencode/second", ocr_api_key=""))
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ocr._ask(b"png-bytes", "image/png"))
    assert (e.value.code, e.value.status, e.value.message) == ("ocr_limit", 429, "Лимит бесплатных моделей OpenCode исчерпан")
    assert seen == [("opencode/first", 60), ("opencode/second", 60)]
    second_says.update(text="Модель не смогла обработать фото (APIError: unavailable)", status=502, code="ocr_error")
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ocr._ask(b"png-bytes", "image/png"))
    assert (e.value.code, e.value.status) == ("ocr_error", 502)
    assert e.value.message == ("Ни одна модель не ответила — first: Модель не ответила за отведённое время — попробуйте ещё раз; "
                               "second: Модель не смогла обработать фото (APIError: unavailable)")
    # a single model keeps the whole timeout and its own error, as before the chain
    seen.clear()
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="http://opencode.local",
                                                         ocr_model="opencode/second", ocr_api_key=""))
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ocr._ask(b"png-bytes", "image/png"))
    assert (e.value.code, e.value.message) == ("ocr_error", "Модель не смогла обработать фото (APIError: unavailable)")
    assert seen == [("opencode/second", 120)]


def test_the_chain_also_works_for_an_openai_compatible_endpoint(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    async def fake_ask(data, mime, prompt, model, budget):
        if model == "gone":
            raise svc.ServiceError("Модель не ответила (HTTP 404)", 502, "ocr_error")
        return fake_reply([{"name": "Z Z", "amount": 3}])

    monkeypatch.setattr(ocr, "_ask_openai", fake_ask)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="openai", ocr_base_url="http://api.local/v1",
                                                         ocr_model="gone, spare", ocr_api_key="k"))
    rows, _ = ocr.parse_report(asyncio.run(ocr._ask(b"png-bytes", "image/png")))
    assert rows == [{"name": "Z Z", "amount": 3, "no_amount": False}]


def test_an_openai_compatible_endpoint_is_asked_over_http(monkeypatch):
    """18.12: the openai kind over real HTTP — POST {base}/chat/completions with the photo as a data URL, the
    model's name and the key; the answer is the content of the first choice. (The reply used to be read without
    `await`, so the kind always answered «не так» — the stand's stub caught it.)"""
    import asyncio
    import re
    import socket
    from types import SimpleNamespace

    seen = []

    async def serve(status: int, payload) -> None:
        async def handle(reader, writer):
            head = await reader.readuntil(b"\r\n\r\n")
            length = int(re.search(rb"content-length: (\d+)", head, re.I).group(1))
            body = await reader.readexactly(length)
            headers = {name.lower(): value.strip() for name, _, value in (line.partition(b":") for line in head.split(b"\r\n")[1:]) if value}
            seen.append((head.split(b"\r\n")[0].decode(), headers, json.loads(body)))
            raw = (json.dumps(payload) if isinstance(payload, dict) else payload).encode()
            writer.write(b"HTTP/1.1 " + str(status).encode() + b" X\r\nContent-Type: application/json\r\nContent-Length: "
                         + str(len(raw)).encode() + b"\r\nConnection: close\r\n\r\n" + raw)
            await writer.drain()
            writer.close()
        return await asyncio.start_server(handle, "127.0.0.1", 0)

    async def ask(status: int, payload) -> str:
        server = await serve(status, payload)
        port = server.sockets[0].getsockname()[1]
        monkeypatch.setattr(ocr, "settings", SimpleNamespace(
            ocr_kind="openai", ocr_base_url=f"http://127.0.0.1:{port}/v1", ocr_model="vision-x", ocr_api_key="k"))
        try:
            return await ocr._ask(b"png-bytes", "image/png")
        finally:
            server.close()
            await server.wait_closed()

    good = {"choices": [{"message": {"role": "assistant", "content": fake_reply([{"name": "Z Z", "amount": 3}])}}]}
    rows, _ = ocr.parse_report(asyncio.run(ask(200, good)))
    assert rows == [{"name": "Z Z", "amount": 3, "no_amount": False}]
    method, headers, body = seen[0]
    assert method == "POST /v1/chat/completions HTTP/1.1" and headers[b"authorization"] == b"Bearer k"
    assert body["model"] == "vision-x" and body["temperature"] == 0
    text, picture = body["messages"][0]["content"]
    assert "Фамилия" in text["text"] and picture["image_url"]["url"].startswith("data:image/png;base64,")
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ask(500, {"error": "boom"}))
    assert (e.value.code, e.value.status) == ("ocr_error", 502) and "HTTP 500" in e.value.message
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ask(200, {"answer": "not the OpenAI shape"}))
    assert (e.value.code, e.value.message) == ("ocr_error", "Модель ответила не так, как ждёт OpenAI-совместимый API")
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ask(200, "{not json"))
    assert e.value.code == "ocr_error"  # a broken body is the model's fault too, not a 500 of the app
    with socket.socket() as probe:  # a port nobody listens on — the endpoint is down
        probe.bind(("127.0.0.1", 0))
        dead = probe.getsockname()[1]
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(
        ocr_kind="openai", ocr_base_url=f"http://127.0.0.1:{dead}/v1", ocr_model="m", ocr_api_key=""))
    with pytest.raises(svc.ServiceError) as e:
        asyncio.run(ocr._ask(b"png-bytes", "image/png"))
    assert (e.value.code, e.value.status) == ("ocr_unreachable", 502)


