"""10.12 (просьба заказчика): «Норма выходов» в карточке недели — сколько выходов записано из нормы.

Правило то же, каким понедельник проверяет норму (`violations.norm_of`, `violations.work_days`, те же исключения);
кому та проверка не грозит («без штрафов», «не требовать график», «Не работаю», новичок своей первой недели,
руководители), у того индикатора нет."""

from datetime import timedelta

from app import app_settings, services as svc, violations

from .test_features import THU
from .test_violations import worked

FRI, SAT, SUN = THU + timedelta(days=1), THU + timedelta(days=2), THU + timedelta(days=3)


def member(conn, make_user, **kw):
    """Принятый давно: понедельничная проверка не трогает принятых в проверяемой неделе — индикатор тоже."""
    u = make_user(**kw)
    conn.execute("UPDATE users SET decided_at = '2026-01-01T10:00:00' WHERE id = ?", (u["id"],))
    return u


def norm_of_week(conn, user, offset=0, today=THU):
    return svc.week_view(conn, svc.get_user(conn, user["id"]), offset, today=today)["norm"]


def test_the_week_card_counts_the_booked_exits_against_the_norm(conn, make_user):
    u = member(conn, make_user)
    # Thursday: nothing booked yet, four days of the week left to book (today still counts — an urgent booking)
    assert norm_of_week(conn, u) == {"required": 3, "done": 0, "left": 3, "days_left": 4, "state": "progress",
                                     "personal": False}
    worked(conn, u, [THU, FRI])
    assert norm_of_week(conn, u) == {"required": 3, "done": 2, "left": 1, "days_left": 4, "state": "progress",
                                     "personal": False}
    # the norm is met — green, and the surplus is simply the person's gain
    worked(conn, u, [SAT, SUN])
    assert norm_of_week(conn, u) == {"required": 3, "done": 4, "left": 0, "days_left": 4, "state": "ok",
                                     "personal": False}


def test_days_that_dont_count_and_a_week_that_cant_be_saved(conn, make_user):
    u = member(conn, make_user)
    worked(conn, u, [THU], status="cancelled")  # a day off
    worked(conn, u, [FRI], report_state="no_show")  # didn't come
    worked(conn, u, [SAT], status="pre_declared_off")
    assert norm_of_week(conn, u)["done"] == 0
    # Saturday evening: two days left (Saturday and Sunday), three exits needed — red, the norm can't be met
    late = norm_of_week(conn, u, today=SAT)
    assert (late["left"], late["days_left"], late["state"]) == (3, 2, "risk")
    # the same person on Thursday still has time
    assert norm_of_week(conn, u)["state"] == "progress"


def test_a_personal_norm_and_the_switched_off_common_one(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = member(conn, make_user)
    violations.set_norm(conn, owner, u["id"], 2, svc.new_key())
    assert norm_of_week(conn, u) == {"required": 2, "done": 0, "left": 2, "days_left": 4, "state": "progress",
                                     "personal": True}
    # the common norm switched off: personal ones are still checked, so the indicator stays
    app_settings.update(conn, {"attendance_check_enabled": False})
    assert norm_of_week(conn, u)["required"] == 2
    # a personal norm of 0 — no norm for this person
    violations.set_norm(conn, owner, u["id"], 0, svc.new_key())
    assert norm_of_week(conn, u) is None
    # …and everyone else has nothing to show while the common norm is off
    assert norm_of_week(conn, member(conn, make_user)) is None
    app_settings.update(conn, {"attendance_check_enabled": True})
    assert norm_of_week(conn, member(conn, make_user))["required"] == 3


def test_whom_the_check_skips_sees_no_indicator(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    assert norm_of_week(conn, owner) is None
    u = member(conn, make_user)
    conn.execute("UPDATE users SET fines_exempt = 1 WHERE id = ?", (u["id"],))
    assert norm_of_week(conn, u) is None  # «без штрафов» — the norm isn't enforced, so it isn't shown
    conn.execute("UPDATE users SET fines_exempt = 0, schedule_exempt = 1 WHERE id = ?", (u["id"],))
    assert norm_of_week(conn, u) is None  # «не требовать график»
    conn.execute("UPDATE users SET schedule_exempt = 0, work_status = 'not_working' WHERE id = ?", (u["id"],))
    assert norm_of_week(conn, u) is None  # «Не работаю» — no norm while the person is off
    conn.execute("UPDATE users SET work_status = 'working', role = 'admin' WHERE id = ?", (u["id"],))
    assert norm_of_week(conn, u) is None  # an administrator isn't checked against the norm


def test_a_newcomer_has_no_norm_for_the_week_they_were_accepted_in(conn, make_user):
    u = make_user()
    # accepted this Thursday: the Monday check leaves that week alone — there is nothing to show for it…
    conn.execute("UPDATE users SET decided_at = ? WHERE id = ?", (f"{THU.isoformat()}T12:00:00", u["id"]))
    assert norm_of_week(conn, u) is None
    # …but the next week is checked for them as for everyone else
    assert norm_of_week(conn, u, offset=1) == {"required": 3, "done": 0, "left": 3, "days_left": 7, "state": "progress",
                                               "personal": False}
    # accepted on the Monday of the week — the same; the day before it — the week already counts for them
    conn.execute("UPDATE users SET decided_at = ? WHERE id = ?", (f"{THU - timedelta(days=3)}T09:00:00", u["id"]))
    assert norm_of_week(conn, u) is None
    conn.execute("UPDATE users SET decided_at = ? WHERE id = ?", (f"{THU - timedelta(days=4)}T09:00:00", u["id"]))
    assert norm_of_week(conn, u)["required"] == 3


def test_the_next_week_and_trainers(conn, make_user):
    u = member(conn, make_user)
    # the week that hasn't come yet: seven days to book in
    assert norm_of_week(conn, u, offset=1) == {"required": 3, "done": 0, "left": 3, "days_left": 7, "state": "progress",
                                               "personal": False}
    # trainers and instructors are checked against the norm like employees
    conn.execute("UPDATE users SET role = 'trainer' WHERE id = ?", (u["id"],))
    assert norm_of_week(conn, u)["required"] == 3


def test_the_indicator_and_the_monday_check_judge_the_same_people(conn, make_user):
    """One rule for both: the indicator is shown for a week exactly to those who get a violation when that week
    ends short of the norm."""
    people = [member(conn, make_user, first=name) for name in ("Аня", "Борис", "Вера", "Гриша", "Даша")]
    conn.execute("UPDATE users SET fines_exempt = 1 WHERE id = ?", (people[1]["id"],))        # «без штрафов»
    conn.execute("UPDATE users SET schedule_exempt = 1 WHERE id = ?", (people[2]["id"],))     # «не требовать график»
    conn.execute("UPDATE users SET work_status = 'not_working', work_status_at = ? WHERE id = ?",
                 (f"{THU.isoformat()}T12:00:00", people[3]["id"]))                            # «Не работаю»
    conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (people[4]["id"],))          # a manager
    newcomer = make_user(first="Егор")                                                       # accepted on the week's last day
    conn.execute("UPDATE users SET decided_at = ? WHERE id = ?", (f"{SUN.isoformat()}T12:00:00", newcomer["id"]))
    shown = [norm_of_week(conn, u, today=SUN) is not None for u in people]
    assert shown == [True, False, False, False, False] and norm_of_week(conn, newcomer, today=SUN) is None
    # the next Monday the week is checked — nobody booked a single day
    judged = {v["user_id"] for v in violations.scan(conn, 3, today=SUN + timedelta(days=1))}
    assert judged == {u["id"] for u, s in zip(people, shown) if s}
