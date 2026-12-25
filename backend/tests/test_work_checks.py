"""«Замеры» (ТЗ «Пешеходы» №10): загрузка скриншота → черновик → подтверждение, прирост против предыдущего
подтверждённого замера смены (10 → 20 → 27), повтор файла 409, сомнительное распознавание без записи,
правка новой строкой, права (тренер — свои люди), напоминания и удаление аккаунта. OCR в тестах — мок."""

import asyncio
from datetime import date, datetime, timedelta

import pytest

from app import app_settings, jobs, networks, ocr, workchecks
from app import services as svc
from app.config import settings
from app.notify import Notifier

from .test_api import headers, key
from .test_features import FakeNotifier

TODAY = date(2026, 10, 14)  # Wednesday
THU = TODAY + timedelta(days=1)
P = {"start_time": "14:00", "end_time": "22:00", "volume": 50, "location": "Европа"}
PHOTO = b"\xff\xd8\xff" + b"x" * 16  # настоящий JPEG по магическим байтам
PHOTO2 = b"\xff\xd8\xff" + b"y" * 16
PHOTO3 = b"\xff\xd8\xff" + b"z" * 16
PHOTO4 = b"\xff\xd8\xff" + b"w" * 16


class FakeCheck(Notifier):
    """Same as FakeNotifier: the app sends nothing anywhere — the calls land in the list."""

    def __init__(self, conn):
        super().__init__(None, conn)
        self.sent: list[tuple[int, str]] = []

    async def send(self, chat_id, text, markup=None, force=False, silent=False):
        self.sent.append((chat_id, text))
        return True


@pytest.fixture
def notifier(conn):
    return FakeCheck(conn)


@pytest.fixture
def client(conn, notifier):
    from fastapi.testclient import TestClient

    from app.api import create_app

    return TestClient(create_app(conn, notifier))


def shift(conn, user, day=THU, payload=P):
    return svc.create_shift(conn, user, day, dict(payload), svc.new_key(), today=TODAY).shift


def at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=settings.tz)


def mock_ocr(monkeypatch, name="Петров И.", value=20, rows=None):
    """OCR в тестах — мок (как в тестах мастера выплат): rows — готовый ответ match_rows."""
    fixed_rows = rows

    async def fake(conn, data, mime, network_id, user_id=None, confirm=False):
        if fixed_rows is not None:
            return {"rows": fixed_rows, "dropped": [], "ocr_budget": None}
        return {"rows": ocr.match_rows(conn, [{"name": name, "value": value}], network_id),
                "dropped": [], "ocr_budget": None}

    monkeypatch.setattr(ocr, "parse_workcheck_photo", fake)


def upload(client, user_id=None, measured="16:00", day=THU, photo=PHOTO, **params):
    q = f"?measured_at={day}T{measured}"
    if user_id is not None:
        q += f"&user_id={user_id}"
    for k, v in params.items():
        if v is not None:
            q += f"&{k}={v}"
    return client.post(f"/api/admin/work-checks{q}", content=photo, headers=headers(999, "Саня", "Владелец", "boss"))


def confirm_ok(client, check_id):
    return client.post(f"/api/admin/work-checks/{check_id}/confirm", json={"idempotency_key": key()},
                       headers=headers(999, "Саня", "Владелец", "boss"))


def make_trainer(conn, tg, person_id):
    """Тренер во главе сети человека — так, как это делает владелец."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    trainer, _ = svc.create_registration(conn, tg, None, "Тренер", "Тест")
    svc.decide_registration(conn, trainer["id"], True, 999)
    net = networks.create(conn, owner, "Сеть теста", svc.new_key())
    networks.set_trainer(conn, owner, net["id"], trainer["id"], svc.new_key())
    conn.execute("UPDATE users SET network_id = ? WHERE id = ?", (net["id"], person_id))
    return trainer, net["id"]


# ---------------------------------------------------------------- смена, часы, ед/час


def test_shift_match_hours_and_uph(conn, make_user, client, monkeypatch):
    """Смена с 14:00, скрин в 16:00, 20 единиц → 2 ч и 10 ед/ч (пример ТЗ); черновик подтверждается."""
    user = make_user("Иван", "Петров")
    shift(conn, user)
    mock_ocr(monkeypatch, value=20)
    r = upload(client, user["id"], "16:00")
    assert r.status_code == 200
    draft = r.json()["check"]
    assert draft["status"] == "draft" and draft["user_id"] == user["id"] and draft["units"] == 20
    assert draft["hours"] == 2.0 and draft["uph"] == 10.0 and draft["plan_units"] == 50
    assert draft["growth"] == 20 and draft["total"] == 20  # первый замер: прирост = весь объём
    assert draft["point"] == "Европа" and draft["shift_id"]
    r = confirm_ok(client, draft["id"])
    assert r.status_code == 200
    check = r.json()["check"]
    assert check["status"] == "confirmed" and check["hours"] == 2.0 and check["uph"] == 10.0
    assert check["growth"] == 20 and check["total"] == 20 and check["confirmed_at"]
    # день: итог и ед/час человека
    owner = headers(999, "Саня", "Владелец", "boss")
    day = client.get(f"/api/admin/work-checks?day={THU}&user_id={user['id']}", headers=owner).json()
    assert [p["total"] for p in day["people"]] == [20] and day["people"][0]["uph"] == 10.0
    assert day["people"][0]["pct_request"] == 40  # 20 из 50 запрошенных


def test_measured_before_shift_start_is_suspicious(conn, make_user, client, monkeypatch):
    """Время замера раньше начала смены — сомнительное: черновик с причиной, часы не выдумываются."""
    user = make_user("Иван", "Петров")
    shift(conn, user)
    mock_ocr(monkeypatch, value=20)
    draft = upload(client, user["id"], "12:00").json()["check"]
    assert draft["status"] == "draft" and "before_start" in draft["reasons"]
    assert draft["hours"] is None and draft["uph"] is None


def test_no_shift_for_that_day_is_suspicious(conn, make_user, client, monkeypatch):
    user = make_user("Иван", "Петров")
    mock_ocr(monkeypatch, value=20)
    draft = upload(client, user["id"], "16:00").json()["check"]
    assert "no_shift" in draft["reasons"] and draft["shift_id"] is None and draft["plan_units"] is None


# ---------------------------------------------------------------- накопительный vs прирост


def test_cumulative_growth_chain(conn, make_user, client, monkeypatch):
    """10 → 20 → 27: приросты +10, +10, +7, итог 27, а не 57 (пример ТЗ)."""
    user = make_user("Иван", "Петров")
    shift(conn, user)
    owner = headers(999, "Саня", "Владелец", "boss")
    checks = []
    for value, minute, photo in ((10, "16:00", PHOTO), (20, "18:00", PHOTO2), (27, "20:00", PHOTO3)):
        mock_ocr(monkeypatch, value=value)
        draft = upload(client, user["id"], minute, photo=photo).json()["check"]
        r = confirm_ok(client, draft["id"])
        assert r.status_code == 200
        checks.append(r.json()["check"])
    assert [c["growth"] for c in checks] == [10, 10, 7]
    assert [c["total"] for c in checks] == [10, 20, 27]
    assert checks[2]["uph"] == round(27 / 6, 2)  # 14:00 → 20:00 = 6 ч
    day = client.get(f"/api/admin/work-checks?day={THU}&user_id={user['id']}", headers=owner).json()
    assert day["people"][0]["total"] == 27 and day["people"][0]["growth"] == 27
    hist = client.get(f"/api/admin/work-checks/{user['id']}/history", headers=owner).json()["items"]
    assert [h["total"] for h in hist] == [27, 20, 10]


def test_increment_kind_adds_to_previous(conn, make_user, client, monkeypatch):
    """kind=increment: скрин показывает дельту — итог = предыдущий итог + дельта."""
    user = make_user("Иван", "Петров")
    shift(conn, user)
    mock_ocr(monkeypatch, value=10)
    first = upload(client, user["id"], "16:00").json()["check"]
    assert confirm_ok(client, first["id"]).status_code == 200
    mock_ocr(monkeypatch, value=7)
    second = upload(client, user["id"], "18:00", photo=PHOTO2).json()["check"]
    r = client.post(f"/api/admin/work-checks/{second['id']}/confirm",
                    json={"kind": "increment", "idempotency_key": key()},
                    headers=headers(999, "Саня", "Владелец", "boss"))
    check = r.json()["check"]
    assert check["kind"] == "increment" and check["units"] == 7 and check["growth"] == 7 and check["total"] == 17


def test_lower_than_prev_is_doubtful(conn, make_user, client, monkeypatch):
    """Распознанное меньше предыдущего подтверждённого — черновик спрашивает (исправление или другая смена),
    записи нет, пока загрузивший не подтвердит."""
    user = make_user("Иван", "Петров")
    shift(conn, user)
    owner = headers(999, "Саня", "Владелец", "boss")
    mock_ocr(monkeypatch, value=20)
    first = upload(client, user["id"], "16:00").json()["check"]
    confirm_ok(client, first["id"])
    mock_ocr(monkeypatch, value=15)
    draft = upload(client, user["id"], "18:00", photo=PHOTO2).json()["check"]
    assert draft["status"] == "draft" and "lower_than_prev" in draft["reasons"]
    hist = client.get(f"/api/admin/work-checks/{user['id']}/history", headers=owner).json()["items"]
    assert len(hist) == 1  # сомнительный замер не записался


# ---------------------------------------------------------------- повтор файла, черновики, правка


def test_same_file_twice_is_409(conn, make_user, client, monkeypatch):
    user = make_user("Иван", "Петров")
    shift(conn, user)
    mock_ocr(monkeypatch, value=20)
    assert upload(client, user["id"], "16:00").status_code == 200
    r = upload(client, user["id"], "16:00")
    assert r.status_code == 409 and r.json()["code"] == "duplicate"
    # другой файл по той же смене — работает
    assert upload(client, user["id"], "18:00", photo=PHOTO2).status_code == 200


def test_draft_cleaned_after_24h(conn, make_user, client, monkeypatch):
    user = make_user("Иван", "Петров")
    mock_ocr(monkeypatch, value=20)
    draft = upload(client, user["id"]).json()["check"]
    conn.execute("UPDATE work_checks SET created_at = ? WHERE id = ?",
                 ((datetime.now(settings.tz) - timedelta(hours=25)).isoformat(timespec="seconds"), draft["id"]))
    upload(client, user["id"], photo=PHOTO2)  # любая загрузка чистит старые черновики
    assert conn.execute("SELECT COUNT(*) FROM work_checks WHERE id = ?", (draft["id"],)).fetchone()[0] == 0


def test_suspicious_recognition_needs_manual_confirm(conn, make_user, client, monkeypatch):
    """ФИО не найдено: ничего не записано, черновик-карточка «кого нашло»; подтверждение вручную."""
    user = make_user("Иван", "Петров")
    shift(conn, user)
    mock_ocr(monkeypatch, name="Незнакомец Х", value=15)
    draft = upload(client).json()["check"]  # без user_id
    assert draft["user_id"] is None and draft["status"] == "draft"
    assert "name_not_found" in draft["reasons"] and draft["ocr_name"] == "Незнакомец Х"
    owner = headers(999, "Саня", "Владелец", "boss")
    assert client.get(f"/api/admin/work-checks/{user['id']}/history", headers=owner).json()["items"] == []
    r = client.post(f"/api/admin/work-checks/{draft['id']}/confirm",
                    json={"user_id": user["id"], "units": 15, "note": "разобрал вручную", "idempotency_key": key()},
                    headers=owner)
    assert r.status_code == 200
    check = r.json()["check"]
    assert check["user_id"] == user["id"] and check["units"] == 15 and check["total"] == 15
    assert check["hours"] == 2.0  # замер в 16:00, смена с 14:00
    assert check["note"] == "разобрал вручную"


def test_ambiguous_names_are_doubtful(conn, make_user, client, monkeypatch):
    """Два однофамильца на скриншоте — черновик без пользователя, ждёт человека."""
    make_user("Иван", "Смирнов")
    make_user("Кирилл", "Смирнов")
    rows = ocr.match_rows(conn, [{"name": "Смирнов", "value": 5}], None)
    assert all(not r["matched"] for r in rows)  # одна фамилия на двоих — сам match_rows не выбирает
    mock_ocr(monkeypatch, rows=rows)
    draft = upload(client).json()["check"]
    assert draft["user_id"] is None and "name_ambiguous" in draft["reasons"]
    assert draft["shift_id"] is None and draft["hours"] is None
    # пользователь и смена появляются при подтверждении с явным сотрудником
    r = confirm_ok(client, draft["id"])
    assert r.status_code == 422  # без сотрудника подтверждение невозможно


def test_correct_makes_a_new_row(conn, make_user, client, monkeypatch):
    """Правка — новой строкой (supersedes_id), старая остаётся в истории со статусом corrected (§23 п. 10)."""
    user = make_user("Иван", "Петров")
    shift(conn, user)
    owner = headers(999, "Саня", "Владелец", "boss")
    mock_ocr(monkeypatch, value=20)
    first = upload(client, user["id"], "16:00").json()["check"]
    confirmed = confirm_ok(client, first["id"]).json()["check"]
    r = client.post(f"/api/admin/work-checks/{confirmed['id']}/correct",
                    json={"units": 25, "note": "на скрине 25", "idempotency_key": key()}, headers=owner)
    assert r.status_code == 200
    new = r.json()["check"]
    assert new["supersedes_id"] == confirmed["id"] and new["units"] == 25 and new["growth"] == 25
    assert new["total"] == 25 and new["hours"] == 2.0
    old = conn.execute("SELECT status FROM work_checks WHERE id = ?", (confirmed["id"],)).fetchone()["status"]
    assert old == "corrected"
    day = client.get(f"/api/admin/work-checks?day={THU}&user_id={user['id']}", headers=owner).json()
    assert day["people"][0]["total"] == 25  # в итогах дня только подтверждённая правка
    hist = client.get(f"/api/admin/work-checks/{user['id']}/history", headers=owner).json()["items"]
    assert {h["status"] for h in hist} == {"confirmed", "corrected"}


def test_discard_removes_draft(conn, make_user, client, monkeypatch):
    user = make_user("Иван", "Петров")
    mock_ocr(monkeypatch, value=20)
    draft = upload(client, user["id"]).json()["check"]
    r = client.post(f"/api/admin/work-checks/{draft['id']}/discard", json={"idempotency_key": key()},
                    headers=headers(999, "Саня", "Владелец", "boss"))
    assert r.json()["changed"] is True
    assert conn.execute("SELECT COUNT(*) FROM work_checks").fetchone()[0] == 0
    # подтверждённый не удаляется
    draft = upload(client, user["id"]).json()["check"]
    confirm_ok(client, draft["id"])
    r = client.post(f"/api/admin/work-checks/{draft['id']}/discard", json={"idempotency_key": key()},
                    headers=headers(999, "Саня", "Владелец", "boss"))
    assert r.status_code == 409


# ---------------------------------------------------------------- права


def test_trainer_scoped_to_own_people(conn, make_user, client, monkeypatch):
    """Тренер грузит замеры своих людей; чужие — 403; сотрудник без права — 403; грант открывает."""
    owner = headers(999, "Саня", "Владелец", "boss")
    own = make_user("Свой", "Человек")
    other = make_user("Чужой", "Человек")
    trainer, _ = make_trainer(conn, 60, own["id"])
    th = headers(trainer["telegram_id"], "Тренер", "Тест")
    # распознавание не настроено — 409 означает, что проверка прав уже пройдена (иначе было бы 403)
    assert client.post(f"/api/admin/work-checks?user_id={own['id']}&measured_at={THU}T16:00", content=PHOTO,
                       headers=th).status_code == 409

    async def fake(conn, data, mime, network_id, user_id=None, confirm=False):
        return {"rows": [], "dropped": [], "ocr_budget": None}

    monkeypatch.setattr(ocr, "parse_workcheck_photo", fake)
    draft = client.post(f"/api/admin/work-checks?user_id={own['id']}&measured_at={THU}T16:00", content=PHOTO,
                        headers=th).json()["check"]
    assert draft["user_id"] == own["id"] and "no_units" in draft["reasons"]  # доступ есть, распознать нечего
    assert client.post(f"/api/admin/work-checks?user_id={other['id']}&measured_at={THU}T16:00", content=PHOTO,
                       headers=th).status_code == 403
    # сотрудник без права — 403
    worker, _ = svc.create_registration(conn, 70, None, "Сотрудник", "Тест")
    svc.decide_registration(conn, worker["id"], True, 999)
    eh = headers(70, "Сотрудник", "Тест")
    assert client.post(f"/api/admin/work-checks?user_id={own['id']}&measured_at={THU}T16:00", content=PHOTO,
                       headers=eh).status_code == 403
    # личный грант «Замеры работы» открывает загрузку (грант действует на всю команду, 30.11)
    conn.execute("INSERT INTO user_grants (user_id, capability, granted_at, granted_by) VALUES (?, 'work_checks', 't', 999)",
                 (worker["id"],))
    r = client.post(f"/api/admin/work-checks?user_id={own['id']}&measured_at={THU}T16:00", content=PHOTO2, headers=eh)
    assert r.status_code == 200 and r.json()["check"]["user_id"] == own["id"]
    # история и день — тоже с проверкой прав
    assert client.get(f"/api/admin/work-checks/{other['id']}/history", headers=th).status_code == 403
    assert client.get(f"/api/admin/work-checks/{own['id']}/history", headers=th).status_code == 200


def test_confirm_rights_trainer(conn, make_user, client, monkeypatch):
    """Подтвердить может загрузивший-тренер своего; чужой тренер — 403."""
    own = make_user("Свой", "Человек")
    trainer, _ = make_trainer(conn, 60, own["id"])
    outsider = make_user("Чужой", "Тренер")
    net2 = networks.create(conn, svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss"), "Сеть 2", svc.new_key())
    networks.set_trainer(conn, svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss"), net2["id"], outsider["id"], svc.new_key())

    async def fake(conn, data, mime, network_id, user_id=None, confirm=False):
        return {"rows": ocr.match_rows(conn, [{"name": "Человек С.", "value": 10}], network_id),
                "dropped": [], "ocr_budget": None}

    monkeypatch.setattr(ocr, "parse_workcheck_photo", fake)
    draft = client.post(f"/api/admin/work-checks?user_id={own['id']}&measured_at={THU}T16:00", content=PHOTO,
                        headers=headers(trainer["telegram_id"], "Тренер", "Тест")).json()["check"]
    assert client.post(f"/api/admin/work-checks/{draft['id']}/confirm", json={"idempotency_key": key()},
                       headers=headers(outsider["telegram_id"], "Чужой", "Тренер")).status_code == 403
    assert client.post(f"/api/admin/work-checks/{draft['id']}/confirm", json={"idempotency_key": key()},
                       headers=headers(trainer["telegram_id"], "Тренер", "Тест")).status_code == 200


# ---------------------------------------------------------------- событие дня


def test_check_binds_to_running_event(conn, make_user, client, monkeypatch):
    """Замер в день общекомандного события привязывается к нему (event_id) и попадает в его статистику."""
    from app import events

    user = make_user("Иван", "Петров")
    shift(conn, user)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    event = events.create(conn, owner, title="Событие дня", mode="accumulative",
                          starts_at=at(THU, "00:00"), ends_at=at(THU, "23:59"), key=svc.new_key())
    mock_ocr(monkeypatch, value=20)
    draft = upload(client, user["id"], "16:00").json()["check"]
    assert draft["event_id"] == event["id"]
    check = confirm_ok(client, draft["id"]).json()["check"]
    assert check["event_id"] == event["id"]
    checks = workchecks.event_checks(conn, event["id"])
    assert [c["total"] for c in checks] == [20] and checks[0]["user_id"] == user["id"]


# ---------------------------------------------------------------- напоминания


def test_intermediate_reminders_no_spam(conn, make_user, notifier):
    """Каждые 2 часа от начала смены — по одному напоминанию на интервал; повтор в тот же интервал молчит."""
    user = make_user("Иван", "Петров")
    shift(conn, user)
    trainer, _ = make_trainer(conn, 60, user["id"])
    sent = asyncio.run(jobs.workcheck_reminders(conn, notifier, at(THU, "16:05"), 2))
    assert sent == 1
    chats = {chat for chat, _ in notifier.sent}
    assert chats & settings.admin_ids and trainer["telegram_id"] in chats
    assert any("Промежуточный скриншот" in text and "смена с 14:00" in text for _, text in notifier.sent)
    # тот же интервал снова — тишина (одно напоминание на человека на интервал)
    notifier.sent.clear()
    assert asyncio.run(jobs.workcheck_reminders(conn, notifier, at(THU, "16:30"), 2)) == 0
    assert notifier.sent == []
    # 18:00 — второй интервал, 12:00 (до смены) — ничего
    assert asyncio.run(jobs.workcheck_reminders(conn, notifier, at(THU, "18:00"), 2)) == 1
    assert asyncio.run(jobs.workcheck_reminders(conn, notifier, at(THU, "12:00"), 2)) == 0
    # 0 — выключено
    assert asyncio.run(jobs.workcheck_reminders(conn, notifier, at(THU, "20:00"), 0)) == 0


def test_final_reminder_by_settings(conn, make_user, notifier):
    user = make_user("Иван", "Петров")
    shift(conn, user)
    assert asyncio.run(jobs.workcheck_final(conn, notifier, THU)) == 1
    assert any("Итоговый скриншот" in text for _, text in notifier.sent)


def test_reminder_settings_defaults_and_off(conn, make_user, notifier):
    """'' у workcheck_final_time значит «выкл.»; часы по умолчанию — 2; пустое значение можно выставить."""
    cfg = app_settings.get_all(conn)
    assert cfg["workcheck_remind_every_hours"] == 2 and cfg["workcheck_final_time"] == ""
    app_settings.update(conn, {"workcheck_final_time": "20:00"})
    assert app_settings.get_all(conn)["workcheck_final_time"] == "20:00"
    app_settings.update(conn, {"workcheck_final_time": ""})  # сброс обратно — пустое значение разрешено
    assert app_settings.get_all(conn)["workcheck_final_time"] == ""


# ---------------------------------------------------------------- удаление аккаунта


def test_account_delete_removes_work_checks(conn, make_user):
    user = make_user("Иван", "Петров")
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    conn.execute("""INSERT INTO work_checks (user_id, kind, units, status, created_by, created_at)
                    VALUES (?, 'cumulative', 20, 'confirmed', 999, '2026-10-15T16:00:00+03:00')""", (user["id"],))
    svc.delete_account(conn, owner, user["id"], svc.new_key())
    assert conn.execute("SELECT COUNT(*) FROM work_checks").fetchone()[0] == 0
