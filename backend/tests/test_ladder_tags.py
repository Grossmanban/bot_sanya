"""01.12 LADDER (docs/tz-ladder.md §14.5): статусные теги в Telegram-группах через setChatMemberTag
(метод Bot API 10.x, объявленный вручную поверх aiogram 3.17). Тег = текущий статус, у заблокированного — пустой;
выключено — ничего не шлётся; нет права can_manage_tags — однократное предупреждение админам, остальное не ломается.
09.12: вызов идёт через `await bot(метод)`, как все методы aiogram, — и проверен на настоящем Bot без сети."""

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest

from app import app_settings, groups
from app import services as svc

from .test_features import FakeNotifier, run


class FakeBot:
    """Same contract as aiogram's Bot: `await bot(method)` returns the method's result."""

    def __init__(self, fail=False):
        self.calls = []
        self.token = "t"
        self.id = 1
        self.fail = fail

    async def __call__(self, method):
        self.calls.append((method.__api_method__, method.model_dump(warnings=False)))
        if self.fail:
            raise TelegramBadRequest(method=method, message="not enough rights")
        return True


def test_method_goes_through_real_aiogram():
    """The bug of 01.12–09.12: a session is called as `session(bot, method)`, and the method must be a
    TelegramMethod. A real Bot with a recording session must accept ours and hand it over with a full body."""
    seen = []

    class RecordingSession(BaseSession):
        async def close(self):
            pass

        async def make_request(self, bot, method, timeout=None):
            seen.append(method)
            return True

        async def stream_content(self, *args, **kwargs):
            pass

        async def download_file(self, *args, **kwargs):
            pass

    async def scenario():
        bot = Bot(token="1:t", session=RecordingSession())
        assert await groups.set_member_tag(bot, -1001, 42, "PRIME") is True
        assert await groups.set_member_tag(bot, -1001, 42, "") is True

    run(scenario())
    assert [m.__api_method__ for m in seen] == ["setChatMemberTag", "setChatMemberTag"]
    assert seen[0].model_dump(warnings=False) == {"chat_id": -1001, "user_id": 42, "tag": "PRIME"}
    assert seen[1].model_dump(warnings=False)["tag"] == ""          # an empty tag clears it and must be sent
    assert seen[0].__returning__ is bool


def setup(conn, make_user, tags=True):
    app_settings.update(conn, {"ladder_enabled": True, "ladder_group_tags": tags})
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    groups.connect(conn, "main", -1001, "Команда", 999)
    u = make_user()
    conn.execute("INSERT INTO group_members (user_id, kind, state, checked_at) VALUES (?, 'main', 'member', 't')",
                 (u["id"],))
    return owner, u


def test_sync_sets_status_tag(conn, make_user):
    owner, u = setup(conn, make_user)
    conn.execute("UPDATE users SET ladder_status = 'PRIME' WHERE id = ?", (u["id"],))
    bot = FakeBot()
    sent = run(groups.sync_tags(conn, bot, FakeNotifier(conn)))
    assert sent == 1
    method, params = bot.calls[0]
    assert method == "setChatMemberTag"
    assert params == {"chat_id": -1001, "user_id": u["telegram_id"], "tag": "PRIME"}


def test_disabled_sends_nothing(conn, make_user):
    setup(conn, make_user, tags=False)
    bot = FakeBot()
    assert run(groups.sync_tags(conn, bot, FakeNotifier(conn))) == 0
    assert bot.calls == []


def test_blocked_clears_tag(conn, make_user):
    owner, u = setup(conn, make_user)
    conn.execute("UPDATE users SET account_state = 'blocked', ladder_status = 'CHAMP' WHERE id = ?", (u["id"],))
    bot = FakeBot()
    run(groups.sync_tags(conn, bot, FakeNotifier(conn)))
    assert bot.calls[0][1]["tag"] == ""


def test_missing_right_warns_once(conn, make_user):
    setup(conn, make_user)
    bot = FakeBot(fail=True)
    notifier = FakeNotifier(conn)
    assert run(groups.sync_tags(conn, bot, notifier)) == 0
    assert app_settings.get_raw(conn, "ladder_tags_warned") == "1"
    assert any("can_manage_tags" in text for _, text in notifier.sent)
    notifier.sent.clear()
    run(groups.sync_tags(conn, bot, notifier))         # повторно не предупреждает
    assert not any("can_manage_tags" in text for _, text in notifier.sent)
