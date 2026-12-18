"""18.12 (ТЗ онбординга §6, the owner's decision of 18.12): the candidate's rating for choosing on a date — 0–100.

Counted when a list is shown and stored nowhere: the questionnaire changes — the rating changes with it.

    experience   up to 40 — never worked 0; worked without people 10; with people 25; both 30; +10 when
                 «Продажи» is among the directions
    communication up to 20 — the questionnaire's self-assessment (1–10) times two
    availability up to 25 — by the number of convenient days: one day ≈ 4, seven days = 25, proportionally
    waiting      up to 15 — 3 for every day in the onboarding since the questionnaire was sent, while the
                 candidate is waiting (`new` / `scheduled`)

The weights are the owner's decision — they are not picked here. The rating helps to choose and does not choose:
any candidate can be taken. Every part is named and counted — «Опыт с людьми +25», «Продажи +10», «Общение 8/10
+16», «7 дней +25», «Ждёт 6 дней +15»; the points are rounded and add up to the score, so the explanation holds.
"""

from datetime import datetime

from . import services as svc

SALES = "продажи"  # the direction of the settings' list that the bonus and the filter look for
EXPERIENCE = {"none": (0, "Не работал"), "no_people": (10, "Опыт без общения с людьми"), "people": (25, "Опыт с людьми"),
              "both": (30, "Опыт и с людьми, и без")}
SALES_BONUS = 10
DAYS_MAX = 25
WAIT_MAX = 15
WAIT_PER_DAY = 3


def _points(value: float) -> int:
    return int(value + 0.5)


def is_sales(name: str) -> bool:
    return name.strip().casefold() == SALES


def sales_offered(directions: list[str]) -> bool:
    """Whether the filter «опыт в продажах» is offered: only while the category «Продажи» is in the current list of
    directions (ТЗ §6 — «если такая категория предусмотрена в итоговом списке»)."""
    return any(is_sales(d) for d in directions)


def has_sales(app: dict) -> bool:
    """Whether the candidate's experience with people includes the direction «Продажи»."""
    from . import recruiting

    return any(is_sales(p) for p in recruiting._exp_people(app))


def rate(app: dict, now: datetime | None = None) -> dict:
    """The rating of one questionnaire: the score (0–100), how many hours the person has been waiting in the
    onboarding, and the parts with their names."""
    from . import recruiting

    exp, title = EXPERIENCE.get(app.get("exp_kind"), (0, "Опыт не заполнен"))
    parts = [{"key": "experience", "title": title, "points": exp}]
    if has_sales(app):
        parts.append({"key": "sales", "title": "Продажи", "points": SALES_BONUS})
    skill = min(10, app.get("communication") or 0)
    parts.append({"key": "communication", "title": f"Общение {skill}/10", "points": skill * 2})
    days = len(recruiting._days(app))
    parts.append({"key": "days", "title": f"{days} {recruiting._plural(days, 'день', 'дня', 'дней')}",
                  "points": _points(days * DAYS_MAX / 7)})
    waiting = app.get("status") in recruiting.OPEN
    hours = 0.0
    if waiting and app.get("created_at"):
        hours = max(0.0, ((now or svc.now_local()) - datetime.fromisoformat(app["created_at"])).total_seconds() / 3600)
    parts.append({"key": "waiting", "title": f"Ждёт {recruiting.wait_text(hours)}" if waiting else "В онбординге не ждёт",
                  "points": _points(min(WAIT_MAX, hours / 24 * WAIT_PER_DAY))})
    return {"score": min(100, sum(p["points"] for p in parts)), "hours": round(hours, 2), "parts": parts}
