"""25.12 (ТЗ «Пешеходы» №15): черновик мастера выплат на сервере — автосохранение с ревизиями (две вкладки
не затирают друг друга), восстановление после «перезапуска», фото в БД, commit-once и пометка committed;
финальная сверка расчёта (409 calc_changed); шаблон payout_commit_notice и выключатель отправки."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_settings
from app import services as svc
from app.api import create_app
from app.auth import sign_init_data
from app.config import settings
from app.notify import Notifier

from .test_grants import grant
from .test_payout_notify import owner_h
from .test_payouts_manual import world
from .test_rates import WEEK, did


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


STATE = {"title": "Зарплата", "from": WEEK[0].isoformat(), "amounts": {"2": 1200}, "include": {"2": True}}


def user_h(user) -> dict:
    init = sign_init_data({"id": user["telegram_id"], "first_name": user["first_name"]}, settings.bot_token)
    return {"X-Telegram-Init-Data": init}


def commit_body(north, ivan, key, **extra):
    body = {"title": "Зарплата", "date_from": WEEK[0].isoformat(), "date_to": WEEK[-1].isoformat(),
            "network_id": north["id"], "rates": {"rate_base": 120, "rate_lazy": 100, "lazy_threshold": 20,
                                                 "trainer_commission": 10, "instructor_commission": 10,
                                                 "piece_cap": 150},
            "manual": True, "amounts": {str(ivan["id"]): 1200}, "included": [ivan["id"]], "show_blocked": False,
            "choices": [{"user_id": ivan["id"], "include": True, "base_override": None, "amount": 1200}],
            "proof": [], "deduction_proof": [], "notify": False, "notify_all": False, "idempotency_key": key}
    return {**body, **extra}


def test_draft_save_restore_and_revisions(conn, client, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    h = owner_h(client)
    assert client.get("/api/admin/payouts/draft", headers=h).json() == {"draft": None}
    r = client.put("/api/admin/payouts/draft", json={"revision": 0, "state": STATE}, headers=h)
    assert r.status_code == 200 and r.json()["revision"] == 1
    assert r.json()["draft"]["state"] == STATE
    # автосохранение идёт по ревизии из прошлого ответа
    r = client.put("/api/admin/payouts/draft", json={"revision": 1, "state": {**STATE, "step": 2}}, headers=h)
    assert r.status_code == 200 and r.json()["revision"] == 2
    # вторая вкладка со старой ревизией — 409 stale_revision, чужие правки не затёрты
    r = client.put("/api/admin/payouts/draft", json={"revision": 1, "state": {"title": "другая"}}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "stale_revision"
    assert r.json()["draft"]["state"]["step"] == 2
    # «перезапуск»: новый клиент на том же conn видит черновик
    client2 = TestClient(create_app(conn, Notifier(None, conn)))
    r = client2.get("/api/admin/payouts/draft", headers=h)
    assert r.json()["draft"]["revision"] == 2 and r.json()["draft"]["state"]["step"] == 2
    assert client2.delete("/api/admin/payouts/draft", headers=h).json() == {"deleted": True}
    assert client2.get("/api/admin/payouts/draft", headers=h).json() == {"draft": None}


def test_draft_rights_and_bad_state(conn, client, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    grant(conn, owner, vera["id"], review=True)  # не money
    r = client.put("/api/admin/payouts/draft", json={"revision": 0, "state": STATE}, headers=user_h(vera))
    assert r.status_code == 403
    assert client.get("/api/admin/payouts/draft", headers=user_h(vera)).status_code == 403
    h = owner_h(client)
    r = client.put("/api/admin/payouts/draft", json={"revision": 0, "state": [1, 2]}, headers=h)
    assert r.status_code == 422  # состояние мастера — объект (pydantic)


def test_draft_photo_lives_in_the_db(conn, client, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    h = owner_h(client)
    png = bytes.fromhex("89504e470d0a1a0a") + "фото ведомости для черновика".encode()
    r = client.post("/api/admin/payouts/draft/photo", content=png, headers={**h, "Content-Type": "image/png"})
    assert r.status_code == 200, r.text
    photo = r.json()
    assert photo["url"].startswith("/api/media/draft/")
    # то же фото — та же запись (по sha256), без дублей
    r2 = client.post("/api/admin/payouts/draft/photo", content=png, headers={**h, "Content-Type": "image/png"})
    assert r2.json()["id"] == photo["id"]
    assert conn.execute("SELECT COUNT(*) FROM payout_draft_files").fetchone()[0] == 1
    # черновик с фото переживает «перезапуск» и отдаётся по подписанной ссылке
    url = photo["url"]
    q = dict(part.split("=") for part in url.split("?")[1].split("&"))
    r3 = client.get(f"/api/media/draft/{photo['id']}?exp={q['exp']}&sig={q['sig']}", headers=h)
    assert r3.status_code == 200 and r3.content == png
    bad = client.get(f"/api/media/draft/{photo['id']}?exp={q['exp']}&sig={'0' * 64}", headers=h)
    assert bad.status_code == 403


def test_commit_marks_draft_and_repeats_are_safe(conn, client, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)
    h = owner_h(client)
    client.put("/api/admin/payouts/draft", json={"revision": 0, "state": STATE}, headers=h)
    body = commit_body(north, ivan, "k-draft-1")
    r = client.post("/api/admin/payouts", json=body, headers=h)
    assert r.status_code == 200, r.text
    batch_id = r.json()["batch"]["id"]
    # повторный запрос с тем же ключом — та же выплата, вторая не создана
    r2 = client.post("/api/admin/payouts", json=body, headers=h)
    assert r2.json()["batch"]["id"] == batch_id and r2.json()["batch"].get("repeated") is True
    assert conn.execute("SELECT COUNT(*) FROM payout_batches").fetchone()[0] == 1
    # черновик помечен committed; восстановление открывает итог, а не нового мастера
    draft = client.get("/api/admin/payouts/draft", headers=h).json()["draft"]
    assert draft["committed_batch_id"] == batch_id and draft["committed_at"]
    r3 = client.put("/api/admin/payouts/draft", json={"revision": draft["revision"], "state": {"x": 1}}, headers=h)
    assert r3.status_code == 409 and r3.json()["code"] == "committed"
    # «начать новую» — черновик удалён, выплата осталась
    assert client.delete("/api/admin/payouts/draft", headers=h).json() == {"deleted": True}
    assert client.get("/api/admin/payouts", headers=h).json()["items"][0]["id"] == batch_id


def test_commit_final_check_calc_changed(conn, client, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)
    h = owner_h(client)
    from app import finance
    body = commit_body(north, ivan, "k-calc-1", expected={str(ivan["id"]): 1200})
    # владелец подтвердил 1200, а после предпросмотра пришёл штраф 300 — сервер не фиксирует старое
    finance.record(conn, user_id=ivan["id"], type="fine", amount=300, reason="опоздание", actor_tg=999)
    r = client.post("/api/admin/payouts", json=body, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "calc_changed", r.text
    assert conn.execute("SELECT COUNT(*) FROM payout_batches").fetchone()[0] == 0  # ничего не зафиксировано
    new_total = next(x["total"] for x in r.json()["rows"] if x["user_id"] == ivan["id"])
    assert new_total == 900
    # владелец видел новые суммы — фиксация проходит
    body = commit_body(north, ivan, "k-calc-2", expected={str(ivan["id"]): new_total})
    r2 = client.post("/api/admin/payouts", json=body, headers=h)
    assert r2.status_code == 200 and r2.json()["batch"]["total"] == 900
    # без expected (старый клиент) — сверка не мешает фиксации
    body = commit_body(north, ivan, "k-calc-3",
                       date_from=(WEEK[-1] + timedelta(days=8)).isoformat(),
                       date_to=(WEEK[-1] + timedelta(days=14)).isoformat())
    r3 = client.post("/api/admin/payouts", json=body, headers=h)
    assert r3.status_code == 200, r3.text


def test_commit_notice_template_and_switch(conn, client, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)
    h = owner_h(client)
    d1, d2 = WEEK[0].strftime("%d.%m"), WEEK[-1].strftime("%d.%m")
    r = client.post("/api/admin/payouts", json=commit_body(north, ivan, "k-notice-1", notify=True, notify_all=True),
                    headers=h)
    assert r.status_code == 200
    client.get("/healthz")
    bid = r.json()["batch"]["id"]
    row = conn.execute("SELECT notify_broadcast_id, notify_all FROM payout_batches WHERE id = ?", (bid,)).fetchone()
    assert row["notify_all"] == 1
    notice = conn.execute("SELECT html FROM broadcasts WHERE id = ?", (row["notify_broadcast_id"],)).fetchone()
    assert f"За период с {d1}–{d2} выплатил за вычетом стажировочных, штрафов, вычетов и налогов на лень!" in notice["html"]
    # правка шаблона — текст меняется
    saved = client.put("/api/admin/texts/payout_commit_notice",
                       json={"text": "Выплата {period} на {total} для {people} чел. Банки: {banks}",
                             "idempotency_key": "k-notice-text"}, headers=h)
    assert saved.status_code == 200, saved.text
    body = commit_body(north, ivan, "k-notice-2", notify=True, notify_all=True,
                       date_from=(WEEK[-1] + timedelta(days=8)).isoformat(),
                       date_to=(WEEK[-1] + timedelta(days=14)).isoformat())
    r2 = client.post("/api/admin/payouts", json=body, headers=h)
    assert r2.status_code == 200
    client.get("/healthz")
    row2 = conn.execute("SELECT notify_broadcast_id FROM payout_batches WHERE id = ?",
                        (r2.json()["batch"]["id"],)).fetchone()
    notice2 = conn.execute("SELECT html FROM broadcasts WHERE id = ?", (row2["notify_broadcast_id"],)).fetchone()
    assert "Выплата" in notice2["html"] and "Банки:" in notice2["html"]
    # выключатель: отправки после фиксации нет
    app_settings.update(conn, {"payout_commit_notice_enabled": False})
    body = commit_body(north, ivan, "k-notice-3", notify=True, notify_all=True,
                       date_from=(WEEK[-1] + timedelta(days=15)).isoformat(),
                       date_to=(WEEK[-1] + timedelta(days=21)).isoformat())
    r3 = client.post("/api/admin/payouts", json=body, headers=h)
    assert r3.status_code == 200
    client.get("/healthz")
    row3 = conn.execute("SELECT notify_broadcast_id FROM payout_batches WHERE id = ?",
                        (r3.json()["batch"]["id"],)).fetchone()
    assert row3["notify_broadcast_id"] is None


def test_draft_tables_go_with_the_account(conn, make_user):
    """Новые таблицы с user_id уходят при удалении аккаунта (протокол test_account_delete)."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Драфт", last="Черновиков")
    conn.execute("INSERT INTO payout_drafts (user_id, state, revision, created_at, updated_at) VALUES (?, '{}', 1, 't', 't')",
                 (u["id"],))
    conn.execute("INSERT INTO payout_draft_files (user_id, mime, data, sha256, created_at) VALUES (?, 'image/png', x'00', 's', 't')",
                 (u["id"],))
    conn.execute("""INSERT INTO payout_batches (title, period_from, period_to, rates, total, created_by, created_at)
                    VALUES ('Т', '2026-01-01', '2026-01-07', '{}', 0, 999, 't')""")
    batch_id = conn.execute("SELECT id FROM payout_batches LIMIT 1").fetchone()[0]
    conn.execute("""INSERT INTO payout_items (batch_id, user_id, role, personal_volume, team_volume, base_calc, base,
                    bonuses, fines, deductions, total, carried_debt) VALUES (?, ?, 'employee', 0, 0, 0, 0, 0, 0, 0, 100, 0)""",
                 (batch_id, u["id"]))
    item_id = conn.execute("SELECT id FROM payout_items WHERE user_id = ?", (u["id"],)).fetchone()[0]
    conn.execute("INSERT INTO payout_marks (payout_item_id, user_id, amount, marked_by, marked_at) VALUES (?, ?, 100, 999, 't')",
                 (item_id, u["id"]))
    deleted, changed = svc.delete_account(conn, owner, u["id"], svc.new_key())
    assert deleted and changed
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    for table in ("payout_drafts", "payout_draft_files", "payout_marks", "payout_items"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (u["id"],)).fetchone()[0] == 0, table
