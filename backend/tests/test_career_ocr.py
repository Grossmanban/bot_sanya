"""10.12: «Заполнить по скриншоту» для карьеры — разбор таблицы качества (сделано/опубликовано/качество),
слияние нескольких скриншотов, сопоставление с командой и запись в недели LADDER (объём = опубликовано,
качество = 100 − качество со скриншота). Отчёты, график и налог на лень не трогаются."""

from datetime import datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient

from app import ladder, ocr
from app import services as svc
from app.api import create_app
from app.config import settings
from app.timeutil import today_local, week_start

from .test_api import headers, key
from .test_features import FakeNotifier


def test_parse_career_report_and_merge():
    reply = '```json\n[{"name": "Боксова Е.", "done": 30, "published": 28, "quality": 96.5},' \
            '{"name": "Ильичев Н.", "done": 25, "published": 25, "quality": null},' \
            '{"name": "Итого", "done": 55, "published": 53, "quality": 90}]\n```'
    rows, dropped = ocr.parse_career_report(reply)
    assert [r["name"] for r in rows] == ["Боксова Е.", "Ильичев Н."] and dropped == ["Итого"]
    assert rows[0]["quality"] == 96.5 and rows[1]["quality"] is None
    merged = ocr.merge_career_rows([rows, [{"name": "Боксова Е.", "done": 10, "published": 10, "quality": 80}]])
    assert len(merged) == 2
    b = [r for r in merged if r["name"] == "Боксова Е."][0]
    assert (b["done"], b["published"]) == (40, 38)
    assert b["quality"] == round((96.5 * 28 + 80 * 10) / 38, 2)   # среднее взвешенное по опубликованному
    with pytest.raises(svc.ServiceError):
        ocr.parse_career_report("не таблица")


def test_match_keeps_career_fields(conn, make_user):
    u = make_user(first="Екатерина", last="Боксова")
    rows = [{"name": "Боксова Е.", "done": 30, "published": 28, "quality": 96.5}]
    matched = ocr.match_rows(conn, rows, None)
    assert matched[0]["matched"] and matched[0]["user_id"] == u["id"]
    assert matched[0]["published"] == 28 and matched[0]["quality"] == 96.5


def week_with_report(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Екатерина", last="Боксова")
    day = today_local() + timedelta(days=1)
    ws = week_start(day)
    s = svc.create_shift(conn, u, day, {"start_time": "10:00", "end_time": "16:00", "volume": 30,
                                       "location": "x"}, key()).shift
    from app import reports
    reports.submit(conn, u, s["id"], 20, "file", "app", key(),
                   now=datetime.combine(day, time(23, 30), tzinfo=settings.tz))
    reports.review(conn, owner, s["id"], "approve", key())
    return owner, u, ws, day


def test_week_source_overrides_only_ladder(conn, make_user):
    owner, u, ws, day = week_with_report(conn, make_user)
    before = ladder.week_stats(conn, u["id"], ws)
    assert before["done"] == 20
    k = key()
    weeks, changed = ladder.set_week_source(conn, owner, ws, [{"user_id": u["id"], "published": 28, "quality_dev": 4.0}], k)
    assert changed and weeks[0]["done"] == 28 and weeks[0]["pct"] == 4.0
    # пересчёт недели из отчётов не стирает источник
    again = ladder.week_stats(conn, u["id"], ws)
    assert again["done"] == 28 and again["pct"] == 4.0 and again["src_published"] == 28
    # отчёт и смена не тронуты
    s = svc.get_user_shift_on(conn, u["id"], day)
    assert s["fact_volume"] == 20
    ev = conn.execute("SELECT * FROM event_logs WHERE event_type = 'LADDER_WEEK_SOURCE_SET'").fetchone()
    assert ev is not None
    # идемпотентность и перезапись источника
    _, again_changed = ladder.set_week_source(conn, owner, ws, [{"user_id": u["id"], "published": 28, "quality_dev": 4.0}], k)
    assert not again_changed
    weeks, _ = ladder.set_week_source(conn, owner, ws, [{"user_id": u["id"], "published": 30, "quality_dev": None}], key())
    assert weeks[0]["done"] == 30 and weeks[0]["pct"] == before["pct"]


def test_week_source_http_and_ocr_not_configured(conn, make_user):
    owner, u, ws, day = week_with_report(conn, make_user)
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.post("/api/admin/ladder/week-source", json={
        "week_start": ws.isoformat(), "rows": [{"user_id": u["id"], "published": 28, "quality_dev": 3.5}],
        "idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and r.json()["weeks"][0]["done"] == 28
    import base64
    r = client.post("/api/admin/ladder/ocr-photo", json={"photos": [{"data": base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()}]}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "ocr_not_configured"
