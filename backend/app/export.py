"""Excel export of shifts, per-person totals and penalties for a period."""

import io
import sqlite3
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import finance, pricing
from .services import ACTIVE, full_name, shortfall

STATUS_RU = {
    "active": "Выход",
    "restored": "Выход (восстановлен)",
    "cancelled": "Отменён",
    "finally_cancelled": "Отменён со штрафом",
    "awaiting_approval": "Ждёт решения",
    "rejected_by_admin": "Отклонён",
    "pre_declared_off": "Выходной",
}
HEADER_FILL = PatternFill("solid", fgColor="161A33")
HEADER_FONT = Font(bold=True, color="FFFFFF")


def _sheet(wb: Workbook, title: str, header: list[str], rows: list[list], widths: list[int], first: bool = False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    ws.append(header)
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center")
    for row in rows:
        ws.append(row)
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 22
    return ws


def build_xlsx(conn: sqlite3.Connection, date_from: date, date_to: date, user_id: int | None = None,
               only: set[int] | None = None) -> bytes:
    """only: restrict to these user ids (a trainer's network)."""
    params: list = [date_from.isoformat(), date_to.isoformat()]
    where = "s.shift_date BETWEEN ? AND ? AND s.status NOT IN ('withdrawn','removed')"
    if user_id:
        where += " AND s.user_id = ?"
        params.append(user_id)
    if only is not None:
        where += f" AND s.user_id IN ({','.join('?' * len(only)) or 'NULL'})"
        params.extend(sorted(only))
    shifts = [
        dict(r)
        for r in conn.execute(
            f"""SELECT s.*, u.first_name, u.last_name, u.username FROM shifts s JOIN users u ON u.id = s.user_id
                WHERE {where} ORDER BY s.shift_date, s.start_time IS NULL, s.start_time, u.first_name""",
            params,
        )
    ]

    wb = Workbook()
    from .rates import Book

    book = Book.load(conn)

    def own(s: dict) -> dict:  # the person's rates: personal / network / common
        return book.user_rates(s["user_id"])

    totals: dict[int, dict] = {}
    for s in shifts:
        t = totals.setdefault(
            s["user_id"],
            {"name": full_name(s), "username": s["username"] or "", "shifts": 0, "plan": 0, "fact": 0, "no_fact": 0,
             "plan_pay": 0, "fact_pay": 0, "cancelled": 0, "penalties": 0, "off": 0, "short": 0, "short_shifts": 0},
        )
        if s["status"] in ACTIVE:
            t["shifts"] += 1
            # 19.11: a shift assigned by its point alone has no volume yet
            t["plan"] += s["volume"] or 0
            if s["volume"]:
                t["plan_pay"] += pricing.expected_pay(s["volume"], own(s))
            if s["fact_volume"] is not None:
                t["fact"] += s["fact_volume"]
                t["fact_pay"] += pricing.expected_pay(s["fact_volume"], own(s), s["volume"])
            else:
                t["no_fact"] += 1
        elif s["status"] in ("cancelled", "finally_cancelled"):
            t["cancelled"] += 1
        elif s["status"] == "pre_declared_off":
            t["off"] += 1
        if shortfall(s):
            t["short"] += shortfall(s)
            t["short_shifts"] += 1
    # money comes from the ledger (ТЗ модуль 4): fines and bonuses that took effect in the period
    money = [t for t in finance.journal(conn, user_id=user_id, only=only, date_from=date_from, date_to=date_to, limit=100_000)]
    for tx in money:
        if tx["status"] not in finance.HAPPENED:
            continue
        user = conn.execute("SELECT * FROM users WHERE id = ?", (tx["user_id"],)).fetchone()
        t = totals.setdefault(
            tx["user_id"],
            {"name": full_name(dict(user)), "username": user["username"] or "", "shifts": 0, "plan": 0, "fact": 0,
             "no_fact": 0, "plan_pay": 0, "fact_pay": 0, "cancelled": 0, "penalties": 0, "off": 0, "short": 0,
             "short_shifts": 0},
        )
        key = {"fine": "penalties", "bonus": "bonuses", "deduction": "deductions"}.get(tx["type"])
        if key:
            t[key] = t.get(key, 0) + tx["amount"]
    total_rows = [
        [t["name"], t["username"], t["shifts"], t["plan"], t["fact"], t["no_fact"], t["short_shifts"], t["short"],
         t["plan_pay"], t["fact_pay"], t["cancelled"], t["off"], t["penalties"], t.get("bonuses", 0),
         t.get("deductions", 0), t["fact_pay"] - t["penalties"] + t.get("bonuses", 0) - t.get("deductions", 0)]
        for t in sorted(totals.values(), key=lambda x: x["name"])
    ]
    if total_rows:
        total_rows.append(["Итого", "", *[sum(r[i] for r in total_rows) for i in range(2, 16)]])
    ws = _sheet(
        wb, "Итоги",
        ["Сотрудник", "Username", "Выходов", "План, шт.", "Факт, шт.", "Без факта", "Не по норме, смен",
         "Недобор, шт.", "План, ₽", "Факт, ₽", "Отмен", "Выходных", "Штрафы, ₽", "Бонусы, ₽", "Вычеты, ₽",
         "Итог (факт − штрафы + бонусы − вычеты), ₽"],
        total_rows, [24, 16, 10, 11, 11, 11, 18, 13, 12, 12, 9, 11, 12, 12, 12, 30], first=True,
    )
    if total_rows:
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)

    _sheet(
        wb, "Смены",
        ["Дата", "Сотрудник", "Статус", "Начало", "Конец", "Точка", "План, шт.", "Ставка, ₽", "План, ₽",
         "Факт, шт.", "Факт, ₽", "Недобор, шт.", "Штраф за норму, ₽", "Штраф за отмену, ₽", "Срочная"],
        [
            [
                date.fromisoformat(s["shift_date"]).strftime("%d.%m.%Y"), full_name(s), STATUS_RU.get(s["status"], s["status"]),
                s["start_time"] or "", s["end_time"] or "", s["location"] or "", s["volume"] or "",
                pricing.calculate_rate(s["volume"], own(s)) if s["volume"] else "",
                pricing.expected_pay(s["volume"], own(s)) if s["volume"] and s["status"] in ACTIVE else "",
                s["fact_volume"] if s["fact_volume"] is not None else "",
                pricing.expected_pay(s["fact_volume"], own(s), s["volume"]) if s["fact_volume"] is not None else "",
                shortfall(s) or "",
                s["shortfall_penalty"] if s["shortfall_penalty"] is not None else ("без штрафа" if s["shortfall_status"] == "waived" else ""),
                s["penalty_amount"] if s["penalty_amount"] is not None else "",
                "да" if s["is_urgent"] else "",
            ]
            for s in shifts
        ],
        [12, 24, 20, 9, 9, 16, 10, 10, 10, 10, 10, 12, 18, 18, 9],
    )

    _sheet(
        wb, "Штрафы и бонусы",
        ["Дата", "Сотрудник", "Тип", "Причина", "Сумма, ₽", "Статус", "Назначил", "Решение"],
        [
            [date.fromisoformat(tx["event_date"]).strftime("%d.%m.%Y"), tx["name"], finance.TYPE_TITLES[tx["type"]],
             tx["reason"], tx["amount"] if tx["amount"] is not None else "не назначен",
             finance.STATUS_TITLES[tx["status"]], tx["created_by"] or "", tx["decision_comment"] or ""]
            for tx in money
        ],
        [12, 24, 12, 40, 12, 18, 22, 28],
    )

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_filename(date_from: date, date_to: date) -> str:
    return f"grafik_{date_from:%d.%m}-{date_to:%d.%m.%Y}.xlsx"


def analytics_filename(date_from: date, date_to: date) -> str:
    return f"analiz_{date_from:%d.%m}-{date_to:%d.%m.%Y}.xlsx"


def analytics_xlsx(conn: sqlite3.Connection, only: set[int] | None, date_from: date, date_to: date,
                   tolerance: float, show_blocked: bool = False, compare: tuple[date, date] | None = None) -> bytes:
    """09.12: «Экспорт анализа» — листы для загрузки в нейросеть: исходные значения рядом с расчётными.
    Сфера актёра (only), заблокированные по тумблеру; compare — второй период для листа «Сравнение»."""
    from . import analytics
    from .timeutil import week_start

    t = analytics.team(conn, only, date_from, date_to, tolerance, show_blocked)
    ids = sorted(only) if only is not None else None
    marks = ",".join("?" * len(ids)) if ids else "NULL"
    scope = f" AND user_id IN ({marks})" if ids is not None else ""
    lo, hi = date_from.isoformat(), date_to.isoformat()
    nd = lambda v: "нет данных" if v is None else v  # noqa: E731 — null не подменяем нулём

    wb = Workbook()
    tot = t["totals"]
    _sheet(wb, "Команда", ["Показатель", "Значение"], [
        ["Период с", lo], ["Период по", hi], ["Погрешность, ч", tolerance],
        ["Людей", tot["people"]], ["Запрос (план), шт.", tot["requested"]], ["Сделано (факт), шт.", tot["done"]],
        ["Выполнение, %", nd(tot["pct"])], ["Штрафы, ₽", tot["fines"]], ["ед/час", nd(tot["units_per_hour"])],
        ["Подтверждено смен", tot["confirmed_shifts"]], ["Выходов", tot["active_shifts"]],
        [], ["День недели", "Выходов", "Запрос, шт.", "Сделано, шт.", "%", "Штрафы, ₽", "ед/час"],
        *[[analytics.WEEKDAY_RU[w["weekday"]], w["shifts"], w["requested"], w["done"], nd(w["pct"]),
           w["fines"], nd(w["units_per_hour"])] for w in t["weekdays"]],
    ], [26, 16, 14, 14, 10, 12, 10], first=True)

    _sheet(wb, "Сотрудники",
           ["ФИО", "Username", "Заблокирован", "Запрос, шт.", "Сделано, шт.", "Выполнение, %", "Штрафы, ₽",
            "ед/час", "Подтв. смен", "Выходов"],
           [[p["name"], p["username"] or "", "да" if p["blocked"] else "нет", p["requested"], p["done"],
             nd(p["pct"]), p["fines"], nd(p["units_per_hour"]), p["confirmed_shifts"], p["active_shifts"]] for p in t["people"]],
           [24, 16, 13, 12, 12, 13, 11, 9, 12, 9])

    # смены + последние отчёты подтверждённых (массово) — для листов «Дни» и «Производительность»
    sp = [lo, hi] + (ids or [])
    shifts = [dict(r) for r in conn.execute(
        f"SELECT s.*, u.first_name, u.last_name FROM shifts s JOIN users u ON u.id = s.user_id "
        f"WHERE s.shift_date BETWEEN ? AND ? AND s.status NOT IN ('withdrawn','removed'){scope.replace('user_id', 's.user_id')} "
        f"ORDER BY s.shift_date, s.user_id", sp)]
    csids = [s["id"] for s in shifts if s["status"] in ACTIVE and s["report_state"] == "approved" and s["fact_volume"] is not None]
    reps: dict[int, dict] = {}
    if csids:
        cm = ",".join("?" * len(csids))
        for r in conn.execute(f"SELECT * FROM reports WHERE shift_id IN ({cm}) ORDER BY shift_id, attempt", csids):
            reps[r["shift_id"]] = dict(r)
    skipped = {"no_start": 0, "no_report": 0, "before_start": 0, "non_positive": 0, "manual": 0}
    days: dict[str, dict] = {}
    prod_rows = []
    for s in shifts:
        if s["status"] not in ACTIVE:
            continue
        d = days.setdefault(s["shift_date"], {"requested": 0, "done": 0, "confirmed": 0, "fines": 0, "sf": 0, "sh": 0.0})
        d["requested"] += s["volume"] or 0
        if s["report_state"] == "approved" and s["fact_volume"] is not None:
            d["done"] += s["fact_volume"]
            d["confirmed"] += 1
            rep = reps.get(s["id"])
            p = analytics._productivity(conn, s, tolerance, skipped, rep)
            if p.get("units_per_hour") is not None:
                d["sf"] += s["fact_volume"]
                d["sh"] += p["hours"]
            prod_rows.append([s["shift_date"], full_name(s), s["fact_volume"], s["start_time"] or "нет времени",
                              (rep or {}).get("submitted_at", "")[:16].replace("T", " "),
                              p.get("elapsed_hours", "—"), tolerance, p.get("hours", "—"),
                              p.get("units_per_hour", "—"), analytics.SKIP_RU.get(p.get("invalid"), "") if p.get("invalid") else ""])
    # штрафы: журнал (все статусы) + по дням для листа «Дни»
    fp = [lo, hi] + (ids or [])
    fine_rows = []
    for f in conn.execute(
            f"SELECT t.*, u.first_name, u.last_name FROM financial_transactions t JOIN users u ON u.id = t.user_id "
            f"WHERE t.type = 'fine' AND t.event_date BETWEEN ? AND ?{scope.replace('user_id', 't.user_id')} "
            f"ORDER BY t.event_date, t.id", fp):
        f = dict(f)
        fine_rows.append([f["event_date"], full_name(f), analytics.SOURCE_RU.get(f["source"], f["source"]),
                          f["amount"] or 0, f["pieces"] or "—", analytics.STATUS_RU.get(f["status"], f["status"]), f["reason"] or ""])
        if f["status"] in finance.HAPPENED and f["event_date"] in days:
            days[f["event_date"]]["fines"] += f["amount"] or 0
    _sheet(wb, "Дни", ["Дата", "Запрос, шт.", "Сделано, шт.", "Выполнение, %", "Штрафы, ₽", "Подтв. смен", "ед/час"],
           [[d, v["requested"], v["done"], round(v["done"] / v["requested"] * 100, 1) if v["requested"] else "нет данных",
             v["fines"], v["confirmed"], round(v["sf"] / v["sh"], 2) if v["sh"] > 0 else "нет данных"]
            for d, v in sorted(days.items())], [12, 12, 12, 13, 11, 12, 9])
    _sheet(wb, "Штрафы", ["Дата", "ФИО", "Источник", "Сумма, ₽", "Единицы", "Статус", "Причина"],
           fine_rows, [12, 24, 16, 11, 9, 20, 40])

    # качество — журнал оценок (история кто/когда)
    qp = [week_start(date_from).isoformat(), week_start(date_to).isoformat()] + (ids or [])
    qnames = {r["telegram_id"]: full_name(dict(r)) for r in conn.execute("SELECT telegram_id, first_name, last_name FROM users")}
    q_rows = [[q["week_start"], full_name(dict(q)), q["pct"], qnames.get(q["set_by"], str(q["set_by"])),
               q["set_at"][:16].replace("T", " "), q["comment"] or ""]
              for q in conn.execute(
                  f"SELECT q.*, u.first_name, u.last_name FROM quality_marks q JOIN users u ON u.id = q.user_id "
                  f"WHERE q.week_start BETWEEN ? AND ?{scope.replace('user_id', 'q.user_id')} ORDER BY q.week_start, q.id", qp)]
    _sheet(wb, "Качество", ["Неделя (пн)", "ФИО", "Качество, %", "Кто оценил", "Когда", "Комментарий"],
           q_rows, [13, 24, 12, 22, 18, 40])
    _sheet(wb, "Производительность",
           ["Дата", "ФИО", "Факт, шт.", "Начало смены", "Сдача отчёта", "Прошло, ч", "Погрешность, ч", "Расчёт, ч", "ед/час", "Не учтено"],
           prod_rows, [12, 24, 10, 13, 18, 10, 13, 10, 9, 22])

    # 09.12: недоработки при полном объёме — дни, когда команде хватило объёма, а человек сделал меньше запроса
    uw_rows = []
    for p in t["people"]:
        for i in analytics.underwork(conn, p["user_id"], date_from, date_to, limit=1000)["items"]:
            uw_rows.append([i["shift_date"], p["name"], i["plan"], i["fact"], i["shortfall"], i["team_plan"], i["issued"]])
    uw_rows.sort(key=lambda r: (r[0], r[1]))
    _sheet(wb, "Недоработки",
           ["Дата", "ФИО", "Запрос, шт.", "Факт, шт.", "Недобор, шт.", "Запрос команды, шт.", "Выдано, шт."],
           uw_rows, [12, 24, 12, 12, 13, 18, 12])

    if compare:
        t2 = analytics.team(conn, only, compare[0], compare[1], tolerance, show_blocked)
        a, b = t["totals"], t2["totals"]
        cmp_rows = []
        for label, key, is_pct in [("Запрос, шт.", "requested", False), ("Сделано, шт.", "done", False),
                                   ("Выполнение, %", "pct", True), ("Штрафы, ₽", "fines", False),
                                   ("ед/час", "units_per_hour", True), ("Подтв. смен", "confirmed_shifts", False)]:
            av, bv = a[key], b[key]
            delta = round(bv - av, 1) if av is not None and bv is not None else "нет данных"
            cmp_rows.append([label, nd(av), nd(bv), delta])
        _sheet(wb, "Сравнение", ["Показатель", f"А ({lo}–{hi})", f"Б ({compare[0]:%d.%m}–{compare[1]:%d.%m})", "Δ (Б−А)"],
               cmp_rows, [22, 22, 22, 12])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


FUND_KINDS = ("ops", "expenses", "tasks", "audit", "report")


def fund_filename(kind: str, date_from: date | None, date_to: date | None) -> str:
    period = f"_{date_from:%d.%m}-{date_to:%d.%m.%Y}" if date_from and date_to else ""
    return f"fund_{kind}{period}.xlsx"


def fund_xlsx(conn: sqlite3.Connection, kind: str, date_from: date | None, date_to: date | None) -> bytes:
    """11.12 (ТЗ финансовой системы): выгрузка журнала фонда, расходов, задач или аудита владельцу.
    Период — по дате операции (created_at), у расходов — по expense_date; без периода — всё."""
    from . import fund

    def period(column: str) -> tuple[str, list]:
        where, params = [], []
        if date_from:
            where.append(f"substr({column}, 1, 10) >= ?")
            params.append(date_from.isoformat())
        if date_to:
            where.append(f"substr({column}, 1, 10) <= ?")
            params.append(date_to.isoformat())
        return (" WHERE " + " AND ".join(where)) if where else "", params

    wb = Workbook()
    names = {r["telegram_id"]: full_name(dict(r))
             for r in conn.execute("SELECT telegram_id, first_name, last_name FROM users")}
    if kind == "ops":
        sql, params = period("created_at")
        rows = []
        for r in conn.execute(f"SELECT * FROM fund_ops{sql} ORDER BY id", params):
            o = dict(r)
            src = conn.execute("SELECT title FROM fund_sources WHERE id = ?", (o["source_id"],)).fetchone() \
                if o["source_id"] else None
            exp = conn.execute("SELECT title FROM fund_expenses WHERE id = ?", (o["expense_id"],)).fetchone() \
                if o["expense_id"] else None
            rows.append([o["created_at"][:16].replace("T", " "), fund.KIND_TITLES[o["kind"]],
                         fund.CATEGORY_TITLES[o["category"]], o["delta"], src["title"] if src else "",
                         o["task_id"] or "", exp["title"] if exp else "", o["comment"] or "",
                         names.get(o["created_by"], str(o["created_by"]))])
        bal = fund.balances(conn)
        rows.append(["Итого (балансы)", "", "Операционные", bal["ops"], "Команда", bal["team"], "Резерв", bal["reserve"],
                     f"Всего: {bal['total']}"])
        _sheet(wb, "Журнал фонда", ["Дата", "Вид", "Бюджет", "Сумма, ₽", "Источник", "Задача", "Расход", "Комментарий",
                                    "Кто"], rows, [17, 16, 14, 12, 24, 9, 24, 40, 22], first=True)
    elif kind == "expenses":
        sql, params = period("expense_date")
        rows = []
        for r in conn.execute(f"SELECT * FROM fund_expenses{sql} ORDER BY expense_date, id", params):
            e = fund.expense_view(conn, dict(r), names)
            rows.append([e["expense_date"], e["title"], fund.CATEGORY_TITLES[e["category"]], e["subcategory"] or "",
                         e["amount"], e["refunded"], fund.EXPENSE_TITLES[e["status"]],
                         "да" if e["hidden"] else "нет", e["comment"] or "", e["created_by_name"]])
        _sheet(wb, "Расходы", ["Дата", "Название", "Бюджет", "Подкатегория", "Сумма, ₽", "Возвращено, ₽", "Статус",
                               "Скрыт", "Комментарий", "Кто"], rows, [12, 30, 14, 20, 12, 14, 18, 8, 36, 22], first=True)
    elif kind == "tasks":
        sql, params = period("created_at")
        rows = []
        for r in conn.execute(f"SELECT * FROM fund_tasks{sql} ORDER BY id", params):
            t = dict(r)
            rows.append([t["id"], fund.TASK_TITLES[t["status"]], t["amount"], t["paid"], t["amount"] - t["paid"],
                         t["created_at"][:16].replace("T", " "), (t["closed_at"] or "")[:16].replace("T", " "),
                         t["merged_into"] or ""])
        _sheet(wb, "Задачи", ["№", "Статус", "Сумма, ₽", "Внесено, ₽", "Остаток, ₽", "Создана", "Закрыта",
                              "Объединена в"], rows, [7, 20, 12, 13, 12, 17, 17, 14], first=True)
    elif kind == "report":
        # аналитика: книга строится по тому же расчёту fund.analytics, что и экран — числа обязаны совпасть
        a = fund.analytics(conn, date_from, date_to)
        bal = a["balances"]
        rows = [["Период", "", "", "", f"{a['range']['from']} — {a['range']['to']} ({a['range']['days']} дн., шаг: {a['range']['step']})"],
                ["Баланс на начало", bal["opening"]["ops"], bal["opening"]["team"], bal["opening"]["reserve"], bal["opening"]["total"]],
                ["Баланс на конец", bal["closing"]["ops"], bal["closing"]["team"], bal["closing"]["reserve"], bal["closing"]["total"]],
                ["Баланс сейчас", bal["current"]["ops"], bal["current"]["team"], bal["current"]["reserve"], bal["current"]["total"]],
                ["Поступления", "", "", "", a["inflow"]["total"]],
                ["Расходы", "", "", "", a["expenses"]["total"]],
                ["Возвраты", "", "", "", a["expenses"]["refunds"]],
                ["Расходы за вычетом возвратов", "", "", "", a["expenses"]["net"]],
                ["Ожидаемое (задачи + очередь)", "", "", "", a["expected"]["total"]],
                ["Резерв: цель", "", "", "", a["reserve"]["target"]],
                ["Резерв: остаток", "", "", "", a["reserve"]["balance"]],
                ["Резерв: прогресс, %", "", "", "", a["reserve"]["progress"] if a["reserve"]["progress"] is not None else ""],
                ["Средние расходы в месяц", "", "", "", a["reserve"]["avg_monthly_expense"] if a["reserve"]["avg_monthly_expense"] is not None else ""]]
        last = a["reconciliation"]["last"]
        rows.append(["Последняя сверка", "", "", "",
                     f"{last['created_at'][:10]}: посчитано {last['calculated_amount']}, внесено {last['entered_amount']}" if last else "нет"])
        rows.append(["Расхождение сверки", "", "", "", a["reconciliation"]["diff"] if a["reconciliation"]["diff"] is not None else ""])
        _sheet(wb, "Сводка", ["Показатель", "Операционные", "Команда", "Резерв", "Всего / значение"],
               rows, [34, 14, 12, 12, 40], first=True)
        rows = [[r["title"], r["kind"], r["amount"], r["share"] if r["share"] is not None else ""]
                for r in a["inflow"]["by_source"]]
        _sheet(wb, "Поступления по источникам", ["Источник", "Вид", "Сумма, ₽", "Доля, %"], rows, [36, 18, 12, 10])
        rows = [[fund.CATEGORY_TITLES[r["category"]], "", r["amount"]] for r in a["expenses"]["by_category"]]
        rows += [[fund.CATEGORY_TITLES[r["category"]], r["subcategory"], r["amount"]] for r in a["expenses"]["by_subcategory"]]
        _sheet(wb, "Расходы", ["Бюджет", "Подкатегория", "Сумма, ₽"], rows, [16, 28, 12])
        rows = [[d["from"], d["to"], d["ops"], d["team"], d["reserve"], d["total"]] for d in a["dynamics"]]
        _sheet(wb, "Динамика", ["С", "По", "Операционные", "Команда", "Резерв", "Всего"], rows, [12, 12, 14, 12, 12, 12])
        received = {(r["kind"], r["title"]): r["amount"] for r in a["inflow"]["by_source"]}
        rows = [[r["title"], r["amount"], received.get((r["kind"], r["title"]), 0)] for r in a["expected"]["by_source"]]
        for kind, title in (("collection", "Ещё не удержано выплатами: сборы"), ("subscription", "Ещё не удержано выплатами: подписки")):
            rows.append([title, a["expected"]["not_yet_withheld"][kind + "s"], ""])
        _sheet(wb, "Ожидаемое и фактическое", ["Источник", "Ожидается, ₽", "Поступило за период, ₽"], rows, [40, 16, 22])
        rows = [["Подписка", r["title"], r["amount"]] for r in a["subscriptions"]]
        rows += [["Сбор", r["title"], r["amount"]] for r in a["collections"]]
        _sheet(wb, "Подписки и сборы", ["Вид", "Название", "Сумма, ₽"], rows, [12, 40, 12])
    else:  # audit
        sql, params = period("created_at")
        rows = [[a["created_at"][:16].replace("T", " "), names.get(a["created_by"], str(a["created_by"])), a["action"],
                 a["entity"], a["entity_id"] or "", a["comment"] or ""]
                for a in conn.execute(f"SELECT * FROM fund_audit{sql} ORDER BY id", params)]
        _sheet(wb, "Аудит", ["Дата", "Кто", "Действие", "Сущность", "№", "Комментарий"],
               rows, [17, 22, 24, 16, 8, 44], first=True)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


ROLE_RU = {"owner": "Владелец", "admin": "Администратор", "trainer": "Тренер", "instructor": "Инструктор",
           "employee": "Сотрудник"}


def payout_xlsx(batch: dict) -> bytes:
    """Payout registry (ТЗ 11.3): one row per person, then a sheet grouped by bank."""
    wb = Workbook()
    rows = [
        [it["name"], ROLE_RU.get(it["role"], it["role"]), it["network"] or "", it["phone"] or "", it["bank"] or "",
         it["recipient"] or "", it["personal_volume"], it["team_volume"], it["base"], it["bonuses"], it["fines"],
         it["deductions"], it["total"], it["carried_debt"] or ""]
        for it in batch["items"]
    ]
    rows.append(["Итого", "", "", "", "", "", sum(r[6] for r in rows), sum(r[7] for r in rows), sum(r[8] for r in rows),
                 sum(r[9] for r in rows), sum(r[10] for r in rows), sum(r[11] for r in rows), batch["total"],
                 sum(r[13] or 0 for r in rows)])
    ws = _sheet(
        wb, "Реестр",
        ["ФИО", "Роль", "Сеть", "Телефон (СБП)", "Банк", "Получатель", "Объём, шт.", "Командный объём, шт.", "База, ₽",
         "Бонусы, ₽", "Штрафы, ₽", "Вычеты, ₽", "Итого к выплате, ₽", "Остаток долга, ₽"],
        rows, [24, 14, 12, 18, 16, 26, 11, 18, 11, 11, 11, 11, 18, 16], first=True,
    )
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    by_bank = sorted((it for it in batch["items"] if it["total"] > 0), key=lambda it: (it["bank"] or "яя", it["name"]))
    _sheet(wb, "По банкам", ["Банк", "Получатель", "Телефон (СБП)", "Сумма, ₽"],
           [[it["bank"] or "Реквизиты не указаны", it["recipient"] or it["name"], it["phone"] or "", it["total"]] for it in by_bank],
           [20, 28, 18, 12])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
