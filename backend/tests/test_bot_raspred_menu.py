"""10.12 (просьба заказчика): «Распред на сегодня» кнопкой, подсказка про команду убрана, главное меню
в ответ на сообщения — не чаще раза в минуту (защита от спама)."""

from datetime import datetime, timedelta

from aiogram.types import Chat, Message, User

from app import bot
from app import services as svc
from app.timeutil import today_local

from .test_api import key
from .test_features import FakeNotifier, P, run


def message_factory():
    """A private-chat message that records its answers instead of calling Telegram; the list is per message."""
    answers: list = []

    class M(Message):
        async def answer(self, text, reply_markup=None, **kwargs):
            answers.append((text, reply_markup))
            return self

    def make(tg: int, text: str) -> M:
        who = User(id=tg, is_bot=False, first_name="Саня")
        return M(message_id=1, date=datetime.now(), chat=Chat(id=tg, type="private"), from_user=who, text=text)

    return make, answers


def handler(router, name: str):
    return next(h.callback for h in router.message.handlers if getattr(h.callback, "__name__", "") == name)


def test_raspred_today_and_tomorrow_buttons(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    today, tomorrow = today_local(), today_local() + timedelta(days=1)
    a, b = make_user(first="Сегодняшний"), make_user(first="Завтрашний")
    # booked ahead, not urgent: raspred lists only active shifts (awaiting_approval is not in ACTIVE)
    svc.create_shift(conn, a, today, dict(P), key(), today=today - timedelta(days=1))
    svc.create_shift(conn, b, tomorrow, dict(P), key(), today=today)
    raspred = handler(bot.build_router(conn, FakeNotifier(conn)), "raspred")
    make, answers = message_factory()

    run(raspred(make(owner["telegram_id"], bot.RASPRED_TODAY_BUTTON)))
    assert len(answers) == 1 and "Сегодняшний" in answers[0][0] and "Завтрашний" not in answers[0][0]
    # the fresh keyboard rides along: the client keeps the old one until the bot replaces it
    keyboard = answers[0][1]
    assert [[b.text for b in row] for row in keyboard.keyboard] == [[bot.RASPRED_TODAY_BUTTON], [bot.RASPRED_BUTTON]]
    answers.clear()
    run(raspred(make(owner["telegram_id"], bot.RASPRED_BUTTON)))
    assert "Завтрашний" in answers[0][0] and "Сегодняшний" not in answers[0][0]
    answers.clear()
    run(raspred(make(owner["telegram_id"], "/raspred_zavtra")))
    assert "Завтрашний" in answers[0][0]


def test_the_menu_has_no_command_hint_and_both_buttons(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    fallback = handler(bot.build_router(conn, FakeNotifier(conn)), "fallback")
    make, answers = message_factory()
    run(fallback(make(owner["telegram_id"], "привет")))
    texts = [t for t, _ in answers]
    assert any("Главное меню" in t for t in texts)
    assert not any("кнопкой ниже" in t or "/raspred_zavtra" in t for t in texts)
    keyboard = next(markup for _, markup in answers if markup is not None and hasattr(markup, "keyboard"))
    assert [[b.text for b in row] for row in keyboard.keyboard] == [[bot.RASPRED_TODAY_BUTTON], [bot.RASPRED_BUTTON]]


def test_the_new_keyboard_is_pushed_once_to_staff(conn, make_user):
    """10.12: после смены раскладки бот сам шлёт новую клавиатуру персоналу — один раз на версию, не на каждый старт."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    employee = make_user(first="Сотрудник")

    class PushBot:
        def __init__(self):
            self.sent = []

        async def send_message(self, chat_id, text, reply_markup=None, **kw):
            self.sent.append((chat_id, text, reply_markup))

    push_bot = PushBot()
    run(bot.push_raspred_keyboard(push_bot, conn))
    assert [c for c, _, _ in push_bot.sent] == [owner["telegram_id"]]  # сотруднику без raspred — ничего
    assert push_bot.sent[0][2].keyboard[0][0].text == bot.RASPRED_TODAY_BUTTON
    run(bot.push_raspred_keyboard(push_bot, conn))
    assert len(push_bot.sent) == 1  # версия записана — повторный старт не спамит
    assert employee["telegram_id"] not in [c for c, _, _ in push_bot.sent]


def test_ten_messages_get_one_menu_and_the_next_one_only_after_a_minute(conn, make_user, monkeypatch):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    fallback = handler(bot.build_router(conn, FakeNotifier(conn)), "fallback")
    make, answers = message_factory()
    clock = {"now": 1000.0}
    monkeypatch.setattr(bot.time, "monotonic", lambda: clock["now"])

    def tap() -> int:
        answers.clear()
        run(fallback(make(owner["telegram_id"], "болтовня")))
        return sum("Главное меню" in t for t, _ in answers)

    assert sum(tap() for _ in range(10)) == 1  # десять сообщений — один ответ
    clock["now"] += 59
    assert tap() == 0
    clock["now"] += 2
    assert tap() == 1  # минута прошла — меню снова один раз
    assert sum(tap() for _ in range(5)) == 0
