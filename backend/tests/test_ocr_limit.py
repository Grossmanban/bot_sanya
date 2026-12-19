"""18.12: лимит распознаваний — счётчик «до перерыва осталось N», подтверждение на последних, перерыв и
сообщение владельцу, защита от двойной отправки и от повторного того же фото. Устройство — docs/obsidian,
«07 - Выплаты и реквизиты», «Заполнить по фото»."""

import asyncio
import base64
import json
import struct
import time
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import app_settings, jobs, ocr
from app import services as svc
from app.api import create_app
from app.notify import Notifier

from .test_api import headers
from .test_features import TODAY, FakeNotifier, at
from .test_ocr import PNG, fake_reply
from .test_payouts_manual import world
from .test_tz2810_access import Recorder

MOSCOW = ZoneInfo("Europe/Moscow")


@pytest.fixture(autouse=True)
def clean_limit_state():
    """The in-flight marks, the photo cache and the probe claim are the module's own — one test must not see
    another's."""
    ocr._busy.clear()
    ocr._cache.clear()
    ocr._probing = False
    yield
    ocr._busy.clear()
    ocr._cache.clear()
    ocr._probing = False


def limited(monkeypatch, *, limit=3, reserve=2, kind="opencode"):
    """The bridge is configured and its limit is counted: `limit` recognitions per hour, the last `reserve`
    behind a confirmation."""
    monkeypatch.setattr(ocr, "configured", lambda: True)
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(
        ocr_kind=kind, ocr_base_url="http://opencode.local", ocr_model="opencode/x", ocr_api_key="opencode:secret",
        ocr_limit=limit, ocr_reserve=reserve, ocr_window_min=60, tz=MOSCOW))


def guarded(conn, monkeypatch):
    """An app whose owner notices are collected instead of being sent (what the route would tell them)."""
    notifier = Notifier(Recorder(), conn)
    spawned = []

    def spawn(coro):
        spawned.append(coro.__name__)
        coro.close()

    monkeypatch.setattr(notifier, "spawn", spawn)
    return TestClient(create_app(conn, notifier)), spawned


def photo(n: int) -> bytes:
    """A «different» photo N: the sniffer only looks at the magic bytes, the model gets the fake reply."""
    return PNG + bytes([n])


def post_photo(client, data: bytes, **query):
    """POST /admin/payouts/parse-photo as the owner; `query` — confirm=1 / fresh=1."""
    qs = "&".join(f"{k}={v}" for k, v in query.items())
    return client.post(f"/api/admin/payouts/parse-photo?{qs}", content=data, headers={**headers(999), "Content-Type": "image/png"})

def test_the_counter_shows_what_is_left_and_the_last_ones_need_a_confirmation(conn, make_user, monkeypatch):
    """18.12 (просьба владельца: «осталось ещё 9, осталось 8… и защита, чтобы не спалить лимит, отправив 10 раз
    подряд»): every photo is counted, the wizard sees what is left, the last `reserve` go only after the app asked
    (409 ocr_confirm — the refusal itself spends nothing), and at zero comes the pause (429 ocr_limit): the model
    is not asked any more, the owners are told once."""
    world(conn, make_user)
    limited(monkeypatch)
    asked = []

    async def fake_ask(data, mime):
        asked.append(data)
        return fake_reply([{"name": "Иван Петров", "amount": "1 200"}])

    monkeypatch.setattr(ocr, "_ask", fake_ask)
    client, spawned = guarded(conn, monkeypatch)
    listed = client.get("/api/admin/payouts", headers=headers(999)).json()
    assert listed["ocr"] is True and listed["ocr_budget"] == {
        "limit": 3, "left": 3, "reserve": 2, "paused": False, "refused": False, "until": None, "until_hm": None}

    one = post_photo(client, photo(1))
    assert one.status_code == 200 and one.json()["rows"][0]["amount"] == 1200
    assert one.json()["cached"] is False and one.json()["ocr_budget"]["left"] == 2

    two = post_photo(client, photo(2))
    assert two.status_code == 409 and two.json()["code"] == "ocr_confirm"
    assert two.json()["ocr_budget"]["left"] == 2 and len(asked) == 1  # the refusal itself costs nothing
    assert two.json()["detail"] == "До перерыва осталось 2 распознавания. После этого останется 1 распознавание"
    two = post_photo(client, photo(2), confirm=1)
    assert two.status_code == 200 and two.json()["ocr_budget"]["left"] == 1

    three = post_photo(client, photo(3))
    assert three.status_code == 409 and three.json()["code"] == "ocr_confirm"
    assert three.json()["detail"] == "До перерыва осталось 1 распознавание. После этого распознавание остановится до перерыва"
    three = post_photo(client, photo(3), confirm=1)
    budget = three.json()["ocr_budget"]
    assert three.status_code == 200 and budget["left"] == 0 and budget["paused"] is True
    # the pause lasts until the first place of the sliding hour frees — in an hour less a few seconds
    until = datetime.fromisoformat(budget["until"])
    assert timedelta(seconds=3500) < until - datetime.now(timezone.utc) < timedelta(minutes=61)
    assert until.strftime("%H:%M") == budget["until_hm"]
    assert spawned == ["ocr_paused"]  # the owners learn about the pause at once

    four = post_photo(client, photo(4))
    assert four.status_code == 429 and four.json()["code"] == "ocr_limit"
    assert four.json()["detail"].startswith(f"Перерыв в распознавании до {budget['until_hm']} — лимит распознаваний исчерпан")
    assert four.json()["ocr_budget"] == budget
    assert len(asked) == 3 and spawned == ["ocr_paused"]  # nothing reached the model, the same pause is not reported twice
    # the counter lives in the database — a restart of the bot does not give the limit back
    assert len(json.loads(app_settings.get_raw(conn, "ocr_usage"))["spent"]) == 3


def test_the_same_photo_again_costs_nothing(conn, make_user, monkeypatch):
    """18.12: a photo sent again (the picker offered the same file, the wizard was reopened) returns the earlier
    result — the limit is not spent. «Распознать заново» (fresh) asks the model, by the usual rules."""
    world(conn, make_user)
    limited(monkeypatch)
    asked = []

    async def fake_ask(data, mime):
        asked.append(data)
        return fake_reply([{"name": "Иван Петров", "amount": "1 200"}])

    monkeypatch.setattr(ocr, "_ask", fake_ask)
    client, _ = guarded(conn, monkeypatch)
    first = post_photo(client, PNG)
    again = post_photo(client, PNG)
    assert again.status_code == 200 and again.json()["cached"] is True and again.json()["rows"] == first.json()["rows"]
    assert again.json()["ocr_budget"]["left"] == first.json()["ocr_budget"]["left"] == 2 and len(asked) == 1
    # the same bytes for another network are another question — the matches differ
    other = client.post("/api/admin/payouts/parse-photo?network_id=123&confirm=1", content=PNG,
                        headers={**headers(999), "Content-Type": "image/png"})
    assert other.status_code == 200 and other.json()["cached"] is False and len(asked) == 2
    fresh = post_photo(client, PNG, fresh=1, confirm=1)
    assert fresh.status_code == 200 and fresh.json()["cached"] is False and len(asked) == 3
    assert fresh.json()["ocr_budget"]["paused"] is True
    # a duplicate is free even during the pause
    during = post_photo(client, PNG)
    assert during.status_code == 200 and during.json()["cached"] is True and len(asked) == 3


def test_opencode_refusal_closes_the_asking_for_longer_each_time(conn, make_user, monkeypatch):
    """18.12: OpenCode counted differently (a bigger photo weighs more) and refused — its word is the truth. The
    lock is of unknown length (the bridge's «next retry» is only its own wait: 18.12 the limit was still closed
    after two hours of silence, seven hours after it had fallen), so nothing is asked till that moment, and every
    next refusal in a row waits longer — two hours, then four, never more. An answered photo starts the row anew.
    The owners are told at once, and of a long lock — not oftener than every three hours."""
    world(conn, make_user)
    limited(monkeypatch, limit=5)
    told = time.time() + 73 * 60
    asked, refusing = [], [True]

    async def fake_ask(data, mime):
        asked.append(data)
        if refusing[0]:
            raise svc.ServiceError("Лимит бесплатных моделей OpenCode исчерпан", 429, "ocr_limit", {"until": told})
        return fake_reply([{"name": "Иван Петров", "amount": "1 200"}])

    monkeypatch.setattr(ocr, "_ask", fake_ask)
    client, spawned = guarded(conn, monkeypatch)
    first = post_photo(client, photo(1))
    assert first.status_code == 429 and first.json()["code"] == "ocr_limit"
    assert first.json()["detail"] == "Лимит бесплатных моделей OpenCode исчерпан"
    view = first.json()["ocr_budget"]
    assert view["paused"] is True and view["refused"] is True and view["left"] == 0 and view["limit"] == 5
    assert datetime.fromtimestamp(told, tz=MOSCOW).strftime("%H:%M") == view["until_hm"]  # the bridge's hour
    again = post_photo(client, photo(2))
    assert again.status_code == 429
    assert again.json()["detail"] == (f"OpenCode исчерпал лимит бесплатных моделей — распознавание закрыто, ближайшая "
                                      f"попытка не раньше {view['until_hm']}. Суммы можно вписать вручную")
    assert len(asked) == 1 and spawned == ["ocr_paused"]  # nothing reached the model, the same pause is not reported twice
    assert ocr.pause_notice(conn) is None

    def pause_is_over() -> None:  # the named moment has come — the next photo is asked again
        st = ocr._usage(conn)
        st["until"] = time.time() - 1
        ocr._save(conn, st)

    for wait_minutes in (120, 240, 240):  # second, third and fourth refusal in a row: two hours, four, and no more
        pause_is_over()
        before = time.time()
        r = post_photo(client, photo(len(asked) + 1))
        assert r.status_code == 429 and r.json()["ocr_budget"]["refused"] is True
        assert timedelta(minutes=wait_minutes) - timedelta(seconds=5) <= datetime.fromisoformat(r.json()["ocr_budget"]["until"]) \
            - datetime.fromtimestamp(before, tz=MOSCOW) <= timedelta(minutes=wait_minutes, seconds=5)
    assert len(asked) == 4 and spawned == ["ocr_paused"]  # a long lock is not reported every hour

    # the card itself: to the owners at once, with the nearest time (ADMIN_IDS of the test environment is 999)
    n = FakeNotifier(conn)
    asyncio.run(n.ocr_paused(view))
    assert len(n.sent) == 1 and n.sent[0][0] == 999
    assert n.sent[0][1].startswith("⏸ <b>Распознавание фото — перерыв</b>\nOpenCode исчерпал лимит бесплатных "
                                   f"моделей — замок длится часами. Бот проверит сам (первая проверка — не раньше "
                                   f"{view['until_hm']})")
    assert "суммы можно вписать вручную" in n.sent[0][1]

    # the limit is gone: the photo is answered, the counter is whole again and the row of refusals starts anew
    refusing[0] = False
    pause_is_over()
    ok = post_photo(client, photo(9))
    assert ok.status_code == 200 and ok.json()["ocr_budget"]["left"] == 4 and ok.json()["ocr_budget"]["refused"] is False
    assert ocr._usage(conn)["refusals"] == 0
    refusing[0] = True
    first = post_photo(client, photo(10))
    assert first.status_code == 429 and spawned == ["ocr_paused", "ocr_paused"]  # a new lock is news again
    assert ocr._usage(conn)["refusals"] == 1


def test_a_dead_bridge_gives_the_recognition_back(conn, make_user, monkeypatch):
    """18.12: when the model was never asked (the bridge is down, the address is wrong), the place returns to the
    counter; a model that worked and failed (unreadable reply) keeps its place — OpenCode counted it all the same."""
    world(conn, make_user)
    limited(monkeypatch)
    failures = [svc.ServiceError("Сервер opencode недоступен", 502, "ocr_unreachable"),
                svc.ServiceError("Модель ответила не так", 502, "ocr_error")]
    asked = []

    async def fake_ask(data, mime):
        asked.append(data)
        raise failures[len(asked) - 1]

    monkeypatch.setattr(ocr, "_ask", fake_ask)
    client, spawned = guarded(conn, monkeypatch)
    assert post_photo(client, photo(1)).status_code == 502
    assert ocr.budget(conn)["left"] == 3 and ocr._busy == {}
    assert post_photo(client, photo(2)).status_code == 502
    assert ocr.budget(conn)["left"] == 2 and ocr._busy == {} and spawned == []


def test_one_photo_at_a_time_per_person(conn, monkeypatch):
    """18.12: a double tap (or a second device) does not send the same person's photo twice — 409 ocr_busy while
    the first one is being recognized; the mark goes with the answer and expires by itself."""
    limited(monkeypatch, limit=10, reserve=0)
    ocr._enter(conn, 7)
    with pytest.raises(svc.ServiceError) as e:
        ocr._enter(conn, 7)
    assert (e.value.code, e.value.status) == ("ocr_busy", 409)
    assert e.value.message == "Это фото уже распознаётся — дождитесь результата"
    assert ocr.budget(conn)["left"] == 9  # the refused double tap spent nothing
    ocr._enter(conn, 8)  # another person is not held up
    assert ocr.budget(conn)["left"] == 8 and set(ocr._busy) == {7, 8}
    ocr._give_back(conn, 8, None)
    ocr._give_back(conn, 7, None)
    assert ocr._busy == {}
    ocr._enter(conn, 7)  # the mark went with the answer
    ocr._give_back(conn, 7, None)
    assert ocr.budget(conn)["left"] == 7
    ocr._enter(conn, 5)
    ocr._busy[5] = time.time() - 1  # the request died without an answer — the mark must not stick forever
    ocr._enter(conn, 5)
    assert ocr._busy == {5: pytest.approx(time.time() + ocr.TIMEOUT + 30, abs=5)}
    assert ocr.budget(conn)["left"] == 5
    # nothing is counted (a paid endpoint) — the double tap is still kept out
    limited(monkeypatch, limit=0, kind="openai")
    ocr._busy.clear()
    ocr._enter(conn, 3)
    with pytest.raises(svc.ServiceError) as e:
        ocr._enter(conn, 3)
    assert e.value.code == "ocr_busy" and ocr.budget(conn)["left"] is None


def test_the_counter_lives_in_the_database_and_the_window_slides(conn, monkeypatch):
    """18.12: the hour is sliding — a recognition is forgotten an hour after it happened, and when the window is
    simply full the pause ends the moment its first place frees. OpenCode's own pause is kept the same way."""
    limited(monkeypatch)
    now = time.time()
    ocr._save(conn, {"spent": [now - 3700, now - 100, now - 50], "until": 0.0, "noticed": 0.0})
    view = ocr.budget(conn)
    assert (view["left"], view["paused"]) == (1, False)
    ocr._save(conn, {"spent": [now - 3700, now - 100, now - 50, now], "until": 0.0, "noticed": 0.0})
    view = ocr.budget(conn)
    assert (view["left"], view["paused"]) == (0, True)
    assert datetime.fromisoformat(view["until"]).timestamp() == pytest.approx(now - 100 + 3600, abs=5)
    # a short pause (one place freed and used again at once) is not worth a message to the owners
    ocr._save(conn, {"spent": [now - 3550, now, now], "until": 0.0, "noticed": 0.0})
    assert ocr.budget(conn)["paused"] is True and ocr.pause_notice(conn) is None
    ocr._save(conn, {"spent": [now - 100, now - 50, now], "until": 0.0, "noticed": 0.0})
    told = ocr.pause_notice(conn)
    assert told["paused"] is True and ocr.pause_notice(conn) is None  # once per pause
    ocr._save(conn, {"spent": [], "until": now + 1800, "noticed": 0.0})
    view = ocr.budget(conn)
    assert view["paused"] is True and view["left"] == 0  # OpenCode's pause outlives a restart too
    # OpenCode's lock is long and of unknown length: the owners are not reminded of it every half an hour
    ocr._save(conn, {"spent": [], "until": now + 4 * 3600, "noticed_lock": now - 3600})
    assert ocr.pause_notice(conn) is None
    ocr._save(conn, {"spent": [], "until": now + 4 * 3600, "noticed_lock": now - 3 * 3600 - 60})
    assert ocr.pause_notice(conn)["refused"] is True  # …only every three hours
    ocr._save(conn, {"spent": [now - 50, now - 20, now], "until": 0.0, "noticed": now - 3600})
    told = ocr.pause_notice(conn)
    assert told["refused"] is False and told["paused"] is True  # our own short pause — every half an hour


def test_nothing_is_counted_until_the_limit_is_known(conn, monkeypatch):
    """18.12: OCR_LIMIT=0 switches the counter off; other endpoints have no such limit unless a number is set;
    the opencode bridge gets the measured free limit."""
    limited(monkeypatch, limit=0)
    assert ocr.budget(conn)["left"] is None and ocr.budget(conn)["paused"] is False
    ocr._save(conn, {"spent": [], "until": time.time() + 600, "noticed": 0.0})
    assert ocr.budget(conn)["paused"] is True  # OpenCode's own refusal still stops the asking
    ocr._save(conn, {"spent": [], "until": 0.0, "noticed": 0.0})
    limited(monkeypatch, limit=0, kind="openai")
    assert ocr.budget(conn)["limit"] == 0 and ocr.budget(conn)["left"] is None
    for kind, expected in (("opencode", ocr.DEFAULT_LIMIT), ("openai", 0)):  # OCR_LIMIT unset in .env
        monkeypatch.setattr(ocr, "settings", SimpleNamespace(
            ocr_kind=kind, ocr_base_url="http://opencode.local", ocr_model="m", ocr_api_key="", tz=MOSCOW))
        assert ocr.budget(conn)["limit"] == expected
    monkeypatch.setattr(ocr, "settings", SimpleNamespace(ocr_kind="opencode", ocr_base_url="u", ocr_model="m",
                                                         ocr_api_key="", ocr_limit=2, ocr_reserve=5, tz=MOSCOW))
    assert ocr.budget(conn)["reserve"] == 1  # never all of them: one must go without a question


def test_career_screenshots_are_counted_too(conn, make_user, monkeypatch):
    """18.12: «Заполнить по скриншоту» (1–3 screenshots) spends the same limit as the payout photos — by the number
    of screenshots; three that would eat the reserve need the confirmation, and a failure on the way gives back
    the ones that were never sent."""
    world(conn, make_user)
    limited(monkeypatch)
    asked, fail = [], [False]

    async def fake_ask(data, mime, prompt=ocr.PROMPT):
        asked.append(data)
        if fail[0] and len(asked) == 2:
            raise svc.ServiceError("Модель не ответила (HTTP 500)", 502, "ocr_error")
        return '[{"name": "Иван Петров", "done": 30, "published": 28, "quality": 96.5}]'

    monkeypatch.setattr(ocr, "_ask", fake_ask)
    client, _ = guarded(conn, monkeypatch)
    body = {"photos": [{"data": base64.b64encode(photo(n)).decode(), "mime": "image/png"} for n in (1, 2, 3)]}
    assert client.get("/api/admin/ladder", headers=headers(999)).json()["ocr_budget"]["left"] == 3  # the screen's line
    r = client.post("/api/admin/ladder/ocr-photo", json=body, headers=headers(999))
    assert r.status_code == 409 and r.json()["code"] == "ocr_confirm" and asked == []
    assert r.json()["detail"] == ("До перерыва осталось 3 распознавания, а на эти скриншоты уйдёт 3. "
                                  "После этого распознавание остановится до перерыва")
    r = client.post("/api/admin/ladder/ocr-photo?confirm=1", json=body, headers=headers(999))
    assert r.status_code == 200 and r.json()["rows"][0]["published"] == 84  # three screenshots — one person, 28 × 3
    assert r.json()["ocr_budget"]["left"] == 0 and r.json()["ocr_budget"]["paused"] is True
    assert client.get("/api/admin/ladder", headers=headers(999)).json()["ocr_budget"]["paused"] is True
    assert client.post("/api/admin/ladder/ocr-photo?confirm=1", json=body, headers=headers(999)).status_code == 429
    # the bridge died on the second screenshot: the third was never sent — its place returns
    ocr._save(conn, {"spent": [], "until": 0.0, "noticed": 0.0})
    fail[0] = True
    asked.clear()
    r = client.post("/api/admin/ladder/ocr-photo?confirm=1", json=body, headers=headers(999))
    assert r.status_code == 502 and len(asked) == 2  # the first went, the second died, the third was never sent
    assert ocr.budget(conn)["left"] == 1 and ocr._busy == {}
    monkeypatch.setattr(ocr, "configured", lambda: False)
    assert client.get("/api/admin/ladder", headers=headers(999)).json()["ocr_budget"] is None  # nothing is counted


def about_pause(notifier) -> list[str]:
    """What reached the owners about the recognition pause (the tick may well send other things)."""
    return [text for _, text in notifier.sent if "Распознавание фото" in text]


def test_the_probe_picture_is_a_whole_png():
    """18.12: the scheduler's question to the model carries a picture (the same route as a photo) — the literal in
    ocr.py is checked to be a whole 64×64 PNG: a typo in it would make every probe fail."""
    data = ocr.PROBE_PNG
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", data[16:24]) == (64, 64)
    pos, kinds, idat = 8, [], b""
    while pos < len(data):
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + size]
        assert zlib.crc32(kind + body) == struct.unpack(">I", data[pos + 8 + size:pos + 12 + size])[0]
        kinds.append(kind)
        idat += body if kind == b"IDAT" else b""
        pos += 12 + size
    assert pos == len(data) and kinds[0] == b"IHDR" and kinds[-1] == b"IEND" and idat
    zlib.decompress(idat)  # the picture itself is whole


def test_the_pause_end_is_told_to_the_owners_once(conn, make_user, monkeypatch):
    """18.12 (просьба владельца: «чтоб при КД уведомляло в боте»): the pause of our own counter has a known end —
    the scheduler tells the owners once that recognition works again, and only soon after the end (a pause that
    ended hours ago, while the bot was down, is not news). Before the end — nothing."""
    world(conn, make_user)
    limited(monkeypatch, limit=2, reserve=0)

    async def fake_ask(data, mime):
        return fake_reply([{"name": "Иван Петров", "amount": "1 200"}])

    monkeypatch.setattr(ocr, "_ask", fake_ask)
    client, _ = guarded(conn, monkeypatch)
    assert post_photo(client, photo(1)).status_code == 200
    assert post_photo(client, photo(2)).status_code == 200
    assert post_photo(client, photo(3)).status_code == 429  # the pause began — the owners were told by the route
    st = ocr._usage(conn)
    assert st["noticed"] > 0 and st["pause_end"] > time.time() + 50 * 60

    notifier = FakeNotifier(conn)

    def tick():
        return asyncio.run(jobs.tick(conn, notifier, now=at(TODAY, "04:00")))

    assert "ocr_resumed" not in tick()
    assert ocr.pause_ended(conn) is None and about_pause(notifier) == []  # the pause is still on

    # the end has come: the window has freed (the photos are an hour old), the told end is now
    st = ocr._usage(conn)
    st["spent"], st["pause_end"] = [t - 3600 for t in st["spent"]], time.time()
    ocr._save(conn, st)
    assert "ocr_resumed" in tick()
    sent = [(chat, text) for chat, text in notifier.sent if "Распознавание фото" in text]
    assert len(sent) == 1 and sent[0][0] == 999  # ADMIN_IDS of the test environment
    assert sent[0][1].startswith("▶️ <b>Распознавание фото — перерыв кончился</b>\n"
                                 "До перерыва осталось ещё 2 распознавания. ")
    assert "ocr_resumed" not in tick() and len(about_pause(notifier)) == 1  # once

    # the bot was down when the next pause ended: two hours later it is not news
    assert post_photo(client, photo(4)).status_code == 200
    assert post_photo(client, photo(5)).status_code == 200
    assert post_photo(client, photo(6)).status_code == 429  # a new pause — its start is news again
    st = ocr._usage(conn)
    st["spent"], st["pause_end"] = [t - 3600 for t in st["spent"]], time.time() - 2 * 3600
    ocr._save(conn, st)
    assert ocr.pause_ended(conn) is None and "ocr_resumed" not in tick()
    assert len(about_pause(notifier)) == 1


def test_the_scheduler_finds_out_that_opencode_is_open_again(conn, make_user, monkeypatch):
    """18.12 (просьба владельца: «чтоб при КД уведомляло в боте»): OpenCode's lock is long and of unknown length —
    the clock can not tell when it is over, so the scheduler asks the model itself: once the estimated wait is
    over, one small question with a blank picture (the same chain of models, counted like a photo). Still refused —
    the wait grows as after a photo and nobody is bothered. Answered — the lock is lifted and the owners are told.
    The bridge down or the model silent says nothing about the limit: asked again, later every time."""
    world(conn, make_user)
    limited(monkeypatch, limit=5)
    asked, refusing, broken = [], [True], [None]

    async def fake_ask(data, mime, prompt=ocr.PROMPT):
        asked.append((data, prompt))
        if broken[0]:
            raise broken[0]
        if refusing[0]:
            raise svc.ServiceError("Лимит бесплатных моделей OpenCode исчерпан", 429, "ocr_limit")
        return fake_reply([{"name": "Иван Петров", "amount": "1 200"}])

    monkeypatch.setattr(ocr, "_ask", fake_ask)
    client, spawned = guarded(conn, monkeypatch)
    assert post_photo(client, photo(1)).status_code == 429 and spawned == ["ocr_paused"]
    assert ocr._usage(conn)["refusals"] == 1
    assert ocr.probe_due(conn) is False  # the wait the bridge named is not over — nothing is asked

    def wait_is_over() -> None:
        st = ocr._usage(conn)
        st["until"], st["probe_at"] = time.time() - 1, 0.0
        ocr._save(conn, st)

    wait_is_over()
    assert ocr.probe_due(conn) is True and ocr.probe_due(conn) is False  # one probe at a time: the claim is taken
    assert asyncio.run(ocr.probe_lock(conn)) is None  # …still closed
    st = ocr._usage(conn)
    assert st["refusals"] == 2 and st["until"] > time.time() + 110 * 60  # the next wait is two hours, as after a photo
    assert asked[-1] == (ocr.PROBE_PNG, ocr.PROBE_PROMPT) and ocr.probe_due(conn) is False
    assert ocr._probing is False and spawned == ["ocr_paused"]  # a probe that changed nothing tells nobody

    # the bridge is down: it says nothing about the limit — the next try in ten minutes, then later every time
    wait_is_over()
    broken[0] = svc.ServiceError("Сервер opencode недоступен", 502, "ocr_unreachable")
    assert ocr.probe_due(conn) is True and asyncio.run(ocr.probe_lock(conn)) is None
    st = ocr._usage(conn)
    assert st["refusals"] == 2 and st["probe_at"] > time.time() + 9 * 60 and ocr.probe_due(conn) is False
    st["probe_at"] = time.time() - 1
    ocr._save(conn, st)
    assert ocr.probe_due(conn) is True and asyncio.run(ocr.probe_lock(conn)) is None
    assert ocr._usage(conn)["probe_at"] > time.time() + 19 * 60  # the second failure in a row — twenty minutes

    # OpenCode has let the limit go: the answered probe lifts the lock, the owners are told, the probe is counted
    # like a photo (of five recognitions four are left) and photos go through again
    broken[0], refusing[0] = None, False
    wait_is_over()
    assert ocr.probe_due(conn) is True
    view = asyncio.run(ocr.probe_lock(conn))
    assert view["refused"] is False and view["paused"] is False and view["left"] == 4
    st = ocr._usage(conn)
    assert (st["refusals"], st["until"], st["noticed_lock"], st["probe_fails"], st["probe_at"]) == (0, 0.0, 0.0, 0, 0.0)
    n = FakeNotifier(conn)
    asyncio.run(n.ocr_resumed(view, lock=True))
    assert n.sent[0][0] == 999 and n.sent[0][1].startswith(
        "▶️ <b>Распознавание фото — снова работает</b>\nOpenCode отпустил лимит бесплатных моделей.\n"
        "До перерыва осталось ещё 4 распознавания. ")
    r = post_photo(client, photo(2))
    assert r.status_code == 200 and r.json()["ocr_budget"]["left"] == 3 and ocr.probe_due(conn) is False

    # the scheduler itself: the step never waits on the network — the probe goes to the background, its message too
    assert post_photo(client, photo(3)).status_code == 200
    refusing[0] = True
    assert post_photo(client, photo(4), confirm=1).status_code == 429  # a new lock — its start is news again
    wait_is_over()
    refusing[0] = False
    notifier = FakeNotifier(conn)
    probes = []
    monkeypatch.setattr(notifier, "spawn", probes.append)  # what the step handed to the background
    ran = asyncio.run(jobs.tick(conn, notifier, now=at(TODAY, "04:00")))
    assert "ocr_resumed" not in ran and len(probes) == 1 and about_pause(notifier) == []
    asyncio.run(probes.pop())
    assert ocr._usage(conn)["refusals"] == 0 and len(about_pause(notifier)) == 1
    assert about_pause(notifier)[0].startswith("▶️ <b>Распознавание фото — снова работает")
    asyncio.run(jobs.tick(conn, notifier, now=at(TODAY, "04:00")))
    assert probes == [] and len(about_pause(notifier)) == 1  # nothing left to ask


def test_an_old_opencode_lock_does_not_block_another_endpoint(conn, monkeypatch):
    """19.12: после перехода на Gemini прежний замок OpenCode остался в базе — мастер показывал «OpenCode исчерпал
    лимит» и отказывал в фото до названного времени. Замок — собственный мост: с другим распознавателем он не
    блокирует и планировщик его не пробует; с возвратом моста действует снова."""
    limited(monkeypatch, limit=1400, reserve=10, kind="openai")
    now = time.time()
    app_settings.set_raw(conn, ocr.USAGE_KEY, json.dumps(
        {"spent": [], "until": now + 3600, "refusals": 2, "noticed_lock": now, "pause_end": now + 3600}))
    view = ocr.budget(conn)
    assert not view["paused"] and not view["refused"] and view["left"] == 1400
    ocr._enter(conn, 1)  # фото принимается несмотря на старый замок
    assert not ocr.probe_due(conn)  # планировщик не спрашивает Gemini про замок OpenCode

    # с возвратом моста его замок действует снова
    monkeypatch.setattr(ocr.settings, "ocr_kind", "opencode")
    view = ocr.budget(conn)
    assert view["paused"] and view["refused"]

    # замок кончился по часам: мост пробуется, другой endpoint не спрашивается
    app_settings.set_raw(conn, ocr.USAGE_KEY, json.dumps({"spent": [], "until": now - 10, "refusals": 2}))
    assert ocr.probe_due(conn) is True
    ocr._probing = False
    monkeypatch.setattr(ocr.settings, "ocr_kind", "openai")
    assert ocr.probe_due(conn) is False

    # конец перерыва своего счётчика сообщается и при оставшейся строке refusals
    app_settings.set_raw(conn, ocr.USAGE_KEY, json.dumps(
        {"spent": [], "until": 0, "refusals": 2, "pause_end": now - 60, "noticed": now - 3600}))
    assert ocr.pause_ended(conn) is not None
