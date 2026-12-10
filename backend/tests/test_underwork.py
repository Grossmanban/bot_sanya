"""09.12: аналитика недоработок при полном объёме — дни, когда команде выдали >= запрошенного,
а человек сделал меньше своего запроса; в карточке, в виде «Вся команда» и в Excel-экспорте."""

from app import analytics, export
from app import services as svc

from .test_rates import WEEK, did


def issued(conn, day, actual):
    conn.execute(
        "INSERT INTO day_actuals (day, actual, plan, met, set_by, set_at) VALUES (?, ?, ?, 1, 999, 't') "
        "ON CONFLICT(day) DO UPDATE SET actual = excluded.actual", (day.isoformat(), actual, actual))


def test_underwork_counts_only_full_volume_days(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Никита")
    did(conn, u, WEEK[0], 25, plan=30)  # недоработка
    did(conn, u, WEEK[1], 25, plan=30)  # недоработка, но выдача не внесена
    did(conn, u, WEEK[2], 30, plan=30)  # выполнил запрос
    issued(conn, WEEK[0], 30)  # команде хватило
    issued(conn, WEEK[2], 30)
    uw = analytics.underwork(conn, u["id"], WEEK[0], WEEK[-1])
    assert uw["days"] == 1 and uw["shortfall"] == 5
    assert uw["items"][0]["shift_date"] == WEEK[0].isoformat()
    assert uw["items"][0]["team_plan"] == 30 and uw["items"][0]["issued"] == 30

    card = analytics.person(conn, u["id"], WEEK[0], WEEK[-1], 0)
    assert card["underwork"]["days"] == 1
    team = analytics.team(conn, None, WEEK[0], WEEK[-1], 0)
    row = next(p for p in team["people"] if p["user_id"] == u["id"])
    assert row["underwork_days"] == 1


def test_underwork_needs_issued_at_least_requested(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Никита")
    did(conn, u, WEEK[0], 25, plan=30)
    issued(conn, WEEK[0], 29)  # выдали меньше запрошенного — не недоработка
    assert analytics.underwork(conn, u["id"], WEEK[0], WEEK[-1])["days"] == 0
    issued(conn, WEEK[0], 30)
    assert analytics.underwork(conn, u["id"], WEEK[0], WEEK[-1])["days"] == 1


def test_underwork_in_export(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Никита")
    did(conn, u, WEEK[0], 25, plan=30)
    issued(conn, WEEK[0], 30)
    from io import BytesIO

    from openpyxl import load_workbook
    wb = load_workbook(BytesIO(export.analytics_xlsx(conn, None, WEEK[0], WEEK[-1], 0)))
    assert "Недоработки" in wb.sheetnames
    rows = list(wb["Недоработки"].iter_rows(min_row=2, values_only=True))
    assert len(rows) == 1 and rows[0][2] == 30 and rows[0][3] == 25 and rows[0][4] == 5
