"""19.12 (ТЗ улучшения): §7.3 — качественная шкала заполненности объёма fill_level видна сотруднику и при
скрытых цифрах; §7.5 — «Заполнить по скриншоту» пишет неделю всегда с понедельника (любой день нормализуется)."""

from datetime import date, timedelta

import pytest

from app import app_settings, ladder, limits
from app import services as svc

from .test_api import key
from .test_team_limits import book, setup
from .test_violations import person


def test_fill_level_visible_when_figures_hidden(conn, make_user):
    setup(conn, make_user, limit=100)
    app_settings.update(conn, {"team_limits_show_remaining": False})
    ivan = person(conn, make_user, "Иван")
    today = svc.now_local().date()
    low, mid, high, full = (today + timedelta(days=i) for i in (1, 2, 3, 4))
    book(conn, ivan, low, 20)
    book(conn, ivan, mid, 50)
    book(conn, ivan, high, 80)
    book(conn, ivan, full, 100)
    days = {d["date"]: d for d in limits.week_limits(conn, ivan, [low, mid, high, full])["days"]}
    # цифры скрыты, но качественная шкала заполненности есть
    assert days[low.isoformat()]["reserved"] is None
    assert days[low.isoformat()]["fill_level"] == "low"
    assert days[mid.isoformat()]["fill_level"] == "mid"
    assert days[high.isoformat()]["fill_level"] == "high"
    assert days[full.isoformat()]["fill_level"] == "full"


def test_week_source_normalizes_to_monday(conn, make_user):
    app_settings.update(conn, {"ladder_enabled": True})
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user()
    wednesday = date(2026, 10, 7)
    ladder.set_week_source(conn, owner, wednesday, [{"user_id": u["id"], "published": 100, "quality_dev": 10}], key())
    row = conn.execute("SELECT week_start FROM ladder_weeks WHERE user_id = ?", (u["id"],)).fetchone()
    assert row["week_start"] == "2026-10-05"                     # понедельник той же недели


def test_request_allowed_on_nonfull_day_when_volume_exceeds_remaining(conn, make_user):
    """25.12 хотфикс: 409 limit_full приходит и на НЕполном дне, когда объём записи больше остатка. Запрос
    индивидуального разрешения должен создаваться и на неполном дне — сервер не требует полноты дня, а фронтенд
    теперь открывает шторку запроса при limit_full (раньше кнопка была только при state=="full")."""
    setup(conn, make_user, limit=100)
    ivan = person(conn, make_user, "Иван")
    petya = person(conn, make_user, "Петя")
    today = svc.now_local().date()
    day = today + timedelta(days=1)
    book(conn, petya, day, 60)                                   # занято 60 из 100, остаток 40 — день НЕ полон
    with pytest.raises(svc.ServiceError) as e:                   # обычная запись 50 закрыта: 60+50>100
        limits.check_team_limit(conn, ivan, day, 50)
    assert e.value.code == "limit_full"
    req, changed = limits.create_request(conn, ivan, day, 50, "нужно выйти", key())
    assert changed and req["status"] == "pending" and req["volume"] == 50