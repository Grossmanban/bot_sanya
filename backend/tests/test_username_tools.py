"""25.12 (ТЗ «Пешеходы» №6): инструменты Telegram username в «Команде».

1. «Обновить юзернейм»: Telegram переспрашивается в маршруте (get_chat), сервис пишет через touch_username
   и журналирует USERNAME_REFRESHED (старое → новое); нет чата с ботом — 409 no_chat; username не появился —
   200 и username: null. Идемпотентность по ключу.
2. «Напомнить про username»: уведомление сотруднику, журнал USERNAME_REMINDER_SENT.
3. Право «Профили»: держатель личного права может, тренер и обычный сотрудник — нет (403).
"""

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import services as svc
from app.api import create_app
from app.notify import Notifier

from .test_api import headers, key
from .test_grants import grant
from .test_violations import person


class ChatBot:
    """get_chat answers what Telegram would; send_message is remembered (reminders)."""

    def __init__(self, username="fresh_name"):
        self.username = username
        self.sent = []

    async def get_chat(self, chat_id):
        if isinstance(self.username, Exception):
            raise self.username
        return SimpleNamespace(username=self.username)

    async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None, disable_web_page_preview=None):
        self.sent.append((chat_id, text))
        return SimpleNamespace(message_id=len(self.sent))


def owner(conn):
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


def test_refresh_username_updates_and_journals(conn, make_user):
    client = TestClient(create_app(conn, Notifier(ChatBot(), conn)))
    ivan = person(conn, make_user, "Иван")
    k = key()
    r = client.post(f"/api/admin/team/{ivan['id']}/refresh-username",
                    headers=headers(999), json={"idempotency_key": k})
    assert r.status_code == 200 and r.json()["user"]["username"] == "fresh_name"
    assert r.json()["changed"] is True
    assert svc.get_user(conn, ivan["id"])["username"] == "fresh_name"
    rows = conn.execute("SELECT * FROM event_logs WHERE event_type = 'USERNAME_REFRESHED' AND user_id = ?",
                        (ivan["id"],)).fetchall()
    assert len(rows) == 1
    assert json.loads(rows[0]["old_value"])["username"] == "ivan"
    assert json.loads(rows[0]["new_value"])["username"] == "fresh_name"
    # идемпотентность: тот же ключ возвращает то же, второй строки журнала нет
    r2 = client.post(f"/api/admin/team/{ivan['id']}/refresh-username",
                     headers=headers(999), json={"idempotency_key": k})
    assert r2.status_code == 200 and r2.json()["changed"] is False
    assert len(conn.execute("SELECT * FROM event_logs WHERE event_type = 'USERNAME_REFRESHED' AND user_id = ?",
                            (ivan["id"],)).fetchall()) == 1


def test_refresh_without_chat_is_409_no_chat(conn, make_user):
    client = TestClient(create_app(conn, Notifier(ChatBot(username=ValueError("chat not found")), conn)))
    ivan = person(conn, make_user, "Иван")
    r = client.post(f"/api/admin/team/{ivan['id']}/refresh-username",
                    headers=headers(999), json={"idempotency_key": key()})
    assert r.status_code == 409 and r.json()["code"] == "no_chat"
    assert "откройте профиль по ID" in r.json()["detail"]
    # имя пользователя не тронуто
    assert svc.get_user(conn, ivan["id"])["username"] == "ivan"


def test_refresh_still_no_username_returns_null(conn, make_user):
    """Telegram ответил (чат есть), но username человек так и не поставил — 200 и username: null."""
    client = TestClient(create_app(conn, Notifier(ChatBot(username=None), conn)))
    ivan = person(conn, make_user, "Иван")
    r = client.post(f"/api/admin/team/{ivan['id']}/refresh-username",
                    headers=headers(999), json={"idempotency_key": key()})
    assert r.status_code == 200
    assert r.json()["user"]["username"] is None
    assert svc.get_user(conn, ivan["id"])["username"] is None


def test_remind_username_sends_and_journals(conn, make_user):
    bot = ChatBot(username=None)
    client = TestClient(create_app(conn, Notifier(bot, conn)))
    ivan = person(conn, make_user, "Иван")
    r = client.post(f"/api/admin/team/{ivan['id']}/remind-username",
                    headers=headers(999), json={"idempotency_key": key()})
    assert r.status_code == 200
    assert conn.execute("SELECT 1 FROM event_logs WHERE event_type = 'USERNAME_REMINDER_SENT' AND user_id = ?",
                        (ivan["id"],)).fetchone()
    client.get("/healthz")
    assert any(chat == ivan["telegram_id"] and "Имя пользователя" in text for chat, text in bot.sent)


def test_only_profile_right_holders(conn, make_user):
    """Держатель личного права «Профили» обновляет; тренер без права и обычный сотрудник — 403."""
    bot = ChatBot()
    client = TestClient(create_app(conn, Notifier(bot, conn)))
    holder, ivan, vera, oleg = (person(conn, make_user, n) for n in ("Марья", "Иван", "Вера", "Олег"))
    grant(conn, owner(conn), holder["id"], profiles=True)
    conn.execute("UPDATE users SET role = 'trainer' WHERE id = ?", (vera["id"],))

    ok = client.post(f"/api/admin/team/{ivan['id']}/refresh-username",
                     headers=headers(holder["telegram_id"], "Марья", "Иванова", "marya"), json={"idempotency_key": key()})
    assert ok.status_code == 200 and ok.json()["user"]["username"] == "fresh_name"

    denied = client.post(f"/api/admin/team/{ivan['id']}/refresh-username",
                         headers=headers(vera["telegram_id"], "Вера", "Тренер", "vera"), json={"idempotency_key": key()})
    assert denied.status_code == 403
    denied2 = client.post(f"/api/admin/team/{ivan['id']}/remind-username",
                          headers=headers(oleg["telegram_id"], "Олег", "Сотрудник", "oleg"), json={"idempotency_key": key()})
    assert denied2.status_code == 403


def test_team_list_carries_username(conn, make_user):
    """GET /admin/team по-прежнему отдаёт username — метка «Без username» и чип строятся по нему."""
    client = TestClient(create_app(conn, Notifier(ChatBot(), conn)))
    make_user(first="Иван")
    make_user(first="Петя", username=None)
    r = client.get("/api/admin/team", headers=headers(999))
    assert r.status_code == 200
    names = {u["first_name"]: u["username"] for u in r.json()["items"]}
    assert names["Иван"] == "ivan" and names["Петя"] is None
