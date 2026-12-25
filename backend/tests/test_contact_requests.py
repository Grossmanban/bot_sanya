"""25.12 (ТЗ «Пешеходы» №16): «Запросить замену номера» — таблица contact_requests.

1. Руководитель (право contacts, по своим людям) просит замену — разрешено и когда номер есть, и когда его
   нет; активная заявка одна (409 already_requested); сотрудник получает уведомление; идемпотентность.
2. Статусы: sent «Отправлен» → waiting «Ждёт номер» (сотрудник открыл форму из /me/contacts) → done
   «Выполнен» — заявка закрывается сама, когда контакты подтверждены (заявка сотрудника одобрена или
   руководитель вписал сам); cancelled «Отменён» руководителем. Единый источник номера — user_contacts.
3. Удаление аккаунта уносит заявки.
"""

from fastapi.testclient import TestClient

from app import contacts, services as svc
from app.api import create_app
from app.notify import Notifier

from .test_api import headers, key
from .test_team_limits import setup
from .test_tz2810_access import Recorder
from .test_username_tools import ChatBot
from .test_violations import person


def client_of(conn, bot=None):
    return TestClient(create_app(conn, Notifier(bot or Recorder(), conn)))


def request_row(conn, user_id):
    return conn.execute("SELECT * FROM contact_requests WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                        (user_id,)).fetchone()


def test_lifecycle_done_after_confirmation(conn, make_user):
    owner = setup(conn, make_user)
    bot = ChatBot(username=None)
    client = client_of(conn, bot)
    ivan = person(conn, make_user, "Иван")
    # у Ивана есть подтверждённый номер — запрос всё равно разрешён (§23)
    client.put(f"/api/admin/users/{ivan['id']}/contacts", headers=headers(999),
               json={"contacts": [{"phone": "+79001234567"}], "idempotency_key": key()})
    k = key()
    r = client.post(f"/api/admin/team/{ivan['id']}/contact-request", headers=headers(999),
                    json={"reason": "Номер не отвечает", "idempotency_key": k})
    assert r.status_code == 200
    body = r.json()["request"]
    assert body["status"] == "sent" and body["status_label"] == "Отправлен" and body["reason"] == "Номер не отвечает"
    # уведомление сотруднику
    client.get("/healthz")
    assert any(chat == ivan["telegram_id"] and "заменить номер" in text for chat, text in bot.sent)
    # идемпотентность: тот же ключ — та же заявка, без второго уведомления
    sent_before = len(bot.sent)
    r2 = client.post(f"/api/admin/team/{ivan['id']}/contact-request", headers=headers(999),
                     json={"reason": "Номер не отвечает", "idempotency_key": k})
    assert r2.status_code == 200 and r2.json()["request"]["id"] == body["id"]
    client.get("/healthz")
    assert len(bot.sent) == sent_before
    # вторая активная заявка — 409
    r3 = client.post(f"/api/admin/team/{ivan['id']}/contact-request", headers=headers(999),
                     json={"idempotency_key": key()})
    assert r3.status_code == 409 and r3.json()["code"] == "already_requested"

    # сотрудник открыл форму контактов — «Отправлен» → «Ждёт номер»
    mine = client.get("/api/me/contacts", headers=headers(ivan["telegram_id"], "Иван", "Петров", "ivan"))
    assert mine.status_code == 200
    assert mine.json()["replacement"]["status"] == "waiting"
    assert request_row(conn, ivan["id"])["status"] == "waiting"

    # сотрудник указал новый номер — заявка на контакты; замена ещё ждёт подтверждения
    sent = client.post("/api/me/contacts", headers=headers(ivan["telegram_id"], "Иван", "Петров", "ivan"),
                       json={"contacts": [{"phone": "+79007654321"}], "idempotency_key": key()})
    assert sent.status_code == 200 and sent.json()["state"]["status"] == "pending"
    assert request_row(conn, ivan["id"])["status"] == "waiting"

    # владелец подтверждает контакты — заявка закрывается сама («Выполнен»)
    pending_id = contacts.view(conn, svc.get_user(conn, ivan["id"]))["pending"]["id"]
    ok = client.post(f"/api/admin/profile-requests/{pending_id}/decide", headers=headers(999),
                     json={"approve": True, "idempotency_key": key()})
    assert ok.status_code == 200
    row = request_row(conn, ivan["id"])
    assert row["status"] == "done" and row["decided_at"] is not None
    # единый источник номера: user_contacts обновился, обзвон увидит новый номер
    assert contacts.listing(conn, ivan["id"])[0]["phone"] == "+79007654321"
    # история показывает исход (заявка одна: отправлен → ждёт номер → выполнен)
    hist = client.get(f"/api/admin/team/{ivan['id']}/contact-requests", headers=headers(999))
    assert hist.status_code == 200
    items = hist.json()["items"]
    assert len(items) == 1 and items[0]["status"] == "done" and items[0]["status_label"] == "Выполнен"
    assert items[0]["reason"] == "Номер не отвечает"


def test_without_number_scoped_cancel(conn, make_user):
    """Разрешена и без номера; тренер чужой сети — 403; отмена руководителем; повторная отмена — без изменений."""
    owner = setup(conn, make_user)
    client = client_of(conn)
    olga = person(conn, make_user, "Оля")                    # без номеров вовсе
    r = client.post(f"/api/admin/team/{olga['id']}/contact-request", headers=headers(999),
                    json={"idempotency_key": key()})
    assert r.status_code == 200 and r.json()["request"]["status"] == "sent"
    rid = r.json()["request"]["id"]

    # чужой тренер не решает: ни создать, ни отменить, ни посмотреть
    vera = person(conn, make_user, "Вера")
    conn.execute("UPDATE users SET role = 'trainer' WHERE id = ?", (vera["id"],))
    denied = client.post(f"/api/admin/team/{olga['id']}/contact-request",
                         headers=headers(vera["telegram_id"], "Вера", "Тренер", "vera"), json={"idempotency_key": key()})
    assert denied.status_code == 403
    denied2 = client.post(f"/api/admin/contact-requests/{rid}/cancel",
                          headers=headers(vera["telegram_id"], "Вера", "Тренер", "vera"), json={"idempotency_key": key()})
    assert denied2.status_code == 403
    denied3 = client.get(f"/api/admin/team/{olga['id']}/contact-requests",
                         headers=headers(vera["telegram_id"], "Вера", "Тренер", "vera"))
    assert denied3.status_code == 403

    # владелец отменяет; повтор — без изменений
    ok = client.post(f"/api/admin/contact-requests/{rid}/cancel", headers=headers(999), json={"idempotency_key": key()})
    assert ok.status_code == 200 and ok.json()["request"]["status"] == "cancelled"
    again = client.post(f"/api/admin/contact-requests/{rid}/cancel", headers=headers(999), json={"idempotency_key": key()})
    assert again.status_code == 200 and again.json()["request"]["status"] == "cancelled"
    assert request_row(conn, olga["id"])["status"] == "cancelled"
    # после отмены можно запросить снова
    r2 = client.post(f"/api/admin/team/{olga['id']}/contact-request", headers=headers(999),
                     json={"idempotency_key": key()})
    assert r2.status_code == 200 and r2.json()["request"]["status"] == "sent"


def test_admin_save_closes_request(conn, make_user):
    """Руководитель вписал номера сам (из разговора) — активная заявка закрывается сама."""
    owner = setup(conn, make_user)
    client = client_of(conn)
    ivan = person(conn, make_user, "Иван")
    r = client.post(f"/api/admin/team/{ivan['id']}/contact-request", headers=headers(999),
                    json={"idempotency_key": key()})
    assert r.status_code == 200
    saved = client.put(f"/api/admin/users/{ivan['id']}/contacts", headers=headers(999),
                       json={"contacts": [{"phone": "+79005553535", "label": "основной"}], "idempotency_key": key()})
    assert saved.status_code == 200
    row = request_row(conn, ivan["id"])
    assert row["status"] == "done" and row["decided_at"] is not None


def test_delete_account_takes_requests(conn, make_user):
    """Заявки — данные сотрудника: уходят вместе с аккаунтом (svc.delete_account)."""
    owner = setup(conn, make_user)
    ivan = person(conn, make_user, "Иван")
    contacts.create_replacement(conn, owner, ivan["id"], "номер неверный", key())
    assert request_row(conn, ivan["id"]) is not None
    deleted, changed = svc.delete_account(conn, owner, ivan["id"], key())
    assert deleted and changed
    assert conn.execute("SELECT COUNT(*) FROM contact_requests WHERE user_id = ?", (ivan["id"],)).fetchone()[0] == 0


def test_open_replacement_marks_waiting(conn, make_user):
    """Сервисный переход «Отправлен» → «Ждёт номер» идемпотентен: повторное открытие ничего не меняет."""
    owner = setup(conn, make_user)
    ivan = person(conn, make_user, "Иван")
    contacts.create_replacement(conn, owner, ivan["id"], None, key())
    contacts.open_replacement(conn, svc.get_user(conn, ivan["id"]))
    row = request_row(conn, ivan["id"])
    assert row["status"] == "waiting" and row["seen_at"] is not None
    seen_at = row["seen_at"]
    contacts.open_replacement(conn, svc.get_user(conn, ivan["id"]))
    assert request_row(conn, ivan["id"])["seen_at"] == seen_at
