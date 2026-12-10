"""10.12 (просьба заказчика «пройтись по багам, особенно с уведомлениями и оповещениями»): то, что терялось или
обрывалось.

- сводка: уведомление, пришедшее пока сводка отправлялась, оставалось в очереди (раньше удалялось вместе с ней);
- решение по старой карточке (Telegram не даёт править сообщения старше 48 часов): решение сохранено, человек
  узнаёт о нём, нажатию есть ответ — раньше ошибка правки обрывала обработчик до уведомления;
- одна сломавшаяся работа планировщика не выбивает из тика остальные;
- напоминание о прочтении, которое не дошло, не показывается в квитанциях как «напоминали»."""

from datetime import datetime, timedelta

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Chat, Message, User

from app import bot, digest, jobs
from app import app_settings
from app import services as svc

from .test_api import key
from .test_features import FakeNotifier, P, TODAY, at, run


def owner_of(conn):
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


# ---------------------------------------------------------------- the digest keeps what came in meanwhile


def test_a_notice_that_comes_in_while_the_digest_is_being_sent_waits_for_the_next_one(conn, make_user):
    owner = owner_of(conn)
    app_settings.update(conn, {"staff_digest_enabled": True})
    u = make_user(first="Иван")
    digest.queue(conn, owner["telegram_id"], "schedule", "Иван встал в график")

    class Busy(FakeNotifier):
        """Another event happens exactly while the digest is on its way out."""

        async def send(self, chat_id, text, markup=None, force=False, silent=False):
            digest.queue(conn, chat_id, "staff", "Вера взяла выходной")
            return await super().send(chat_id, text, markup, force, silent)

    n = Busy(conn)
    assert run(digest.flush(conn, n, now=at(TODAY, "13:00"))) == 1
    assert len(n.sent) == 1 and "Иван встал" in n.sent[0][1] and "Вера взяла" not in n.sent[0][1]
    left = [dict(r) for r in conn.execute("SELECT * FROM notify_queue")]
    # before: the chat was cleared whole — the fresh notice was lost
    assert [r["text"] for r in left] == ["Вера взяла выходной"]
    assert run(digest.flush(conn, FakeNotifier(conn), now=at(TODAY, "13:01"))) == 1
    assert conn.execute("SELECT COUNT(*) FROM notify_queue").fetchone()[0] == 0


# ---------------------------------------------------------------- an old card: the decision still reaches the person


def test_a_decision_on_a_card_that_can_no_longer_be_edited_still_tells_the_person(conn, make_user):
    owner = owner_of(conn)
    u = make_user(first="Иван")
    today = svc.now_local().date()
    s = svc.create_shift(conn, u, today, dict(P), key(), today=today).shift
    assert s["status"] == "awaiting_approval"

    class OldCard(Message):
        async def edit_text(self, *args, **kwargs):
            raise TelegramBadRequest(method=None, message="message can't be edited")

    answers: list = []

    class Call(CallbackQuery):
        async def answer(self, text=None, show_alert=None, **kwargs):
            answers.append(text)

    n = FakeNotifier(conn)
    router = bot.build_router(conn, n)
    handler = next(h.callback for h in router.callback_query.handlers if getattr(h.callback, "__name__", "") == "urgent_decide")
    call = Call(id="1", chat_instance="c", data=f"urg:ok:{s['id']}",
                from_user=User(id=owner["telegram_id"], is_bot=False, first_name="Саня"),
                message=OldCard(message_id=1, date=datetime.now(), chat=Chat(id=owner["telegram_id"], type="private"),
                                from_user=User(id=owner["telegram_id"], is_bot=False, first_name="Саня"),
                                text="Срочная заявка Ивана"))
    run(handler(call))  # before: the edit error left the person without the answer and the press without a reaction
    assert svc.get_shift(conn, s["id"])["status"] == "active"
    assert answers == ["✅ Разрешено"]
    assert n.sent and n.sent[0][0] == u["telegram_id"] and "одобрена" in n.sent[0][1]


# ---------------------------------------------------------------- one failing job doesn't stop the tick


def test_one_failing_job_does_not_starve_the_ones_after_it(conn, make_user):
    owner = owner_of(conn)
    u = make_user(first="Иван")
    app_settings.update(conn, {"staff_digest_enabled": True})
    yesterday = TODAY - timedelta(days=1)
    svc.create_shift(conn, u, yesterday, dict(P), key(), today=yesterday)  # an urgent request of a day that passed
    digest.queue(conn, owner["telegram_id"], "schedule", "Иван встал в график")

    class Breaking(FakeNotifier):
        async def urgent_expired(self, shift):
            raise RuntimeError("chat not found")

    ran = run(jobs.tick(conn, Breaking(conn), now=at(TODAY, "13:00")))
    # before: the error threw the digest (and everything after it) out of every tick
    assert "urgent_expired" in ran and "urgent_expired:failed" in ran
    assert any(r.startswith("digest:1") for r in ran)
    assert svc.get_user_shift_on(conn, u["id"], yesterday)["status"] == "rejected_by_admin"
    assert conn.execute("SELECT COUNT(*) FROM notify_queue").fetchone()[0] == 0


# ---------------------------------------------------------------- receipts count only the reminders that arrived


def test_a_reminder_that_did_not_reach_the_person_is_not_counted(conn, make_user):
    owner = owner_of(conn)
    a, b = make_user(first="Аня"), make_user(first="Боря")
    row, recipients = svc.create_broadcast(conn, owner, [], "<b>Важно</b>", True, user_ids=[a["id"], b["id"]],
                                           require_ack=True)
    n = FakeNotifier(conn)
    assert run(n.broadcast(row["id"], recipients, row["html"], True, None, True)) == 2
    assert svc.acknowledge(conn, row["id"], a["telegram_id"]) is True

    class Lost(FakeNotifier):
        dead = None

        async def _deliver(self, chat_id, body, media, markup, kind="photo"):
            return None if chat_id == self.dead else await super()._deliver(chat_id, body, media, markup, kind)

    lost = Lost(conn)
    lost.dead = b["telegram_id"]  # Telegram doesn't take this one
    assert run(lost.broadcast_remind(row["id"])) == 0
    receipt = {d["user_id"]: d for d in svc.broadcast_deliveries(conn, row["id"])}[b["id"]]
    # before: the undelivered reminder showed as «напоминали 1 раз»
    assert receipt["reminders"] == 0 and receipt["reminded_at"] is None
    assert run(n.broadcast_remind(row["id"])) == 1
    receipt = {d["user_id"]: d for d in svc.broadcast_deliveries(conn, row["id"])}[b["id"]]
    assert receipt["reminders"] == 1 and receipt["reminded_at"] is not None
