"""01.12 LADDER (docs/tz-ladder.md §14.5): статусные теги в Telegram-группах через setChatMemberTag
(сырой вызов сессией aiogram). Тег = текущий статус, у заблокированного — пустой; выключено — ничего не шлётся;
нет права can_manage_tags — однократное предупреждение админам, остальное не ломается."""

from aiogram.exceptions import TelegramBadRequest

from app import app_settings, groups
from app import services as svc

from .test_features import FakeNotifier, run


class FakeBot:
    def __init__(self, fail=False):
        self.calls = []
        self.token = "t"
        self.id = 1
        self.fail = fail

        async def session(token, method, params=None, **kw):
            self.calls.append((method, params))
            if self.fail:
                raise TelegramBadRequest(method="setChatMemberTag", message="not enough rights")
            return True

        self.session = session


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
