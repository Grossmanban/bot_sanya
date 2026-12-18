"""Помощники Playwright для снимков стенда (внутри образа bot_sanya-check-shots, каталог /work).
Свой скрипт начинает с `from standkit import *` — и получает open_stand, snapshot, click_tab, click_label, BASE, OUT.
"""
import os
import re

BASE = os.environ.get("SHOTS_BASE", "http://127.0.0.1:8090")    # адрес стенда в его собственной сети (--network container:stand-<тег>)
OUT = os.environ.get("SHOTS_OUT", "/out")                        # сюда кладутся PNG

TABS = ["Работа", "График", "Обучение", "События", "Карьера", "Профиль", "Админ", "Тренер", "Инструктор"]
STAFF = ["Админ", "Тренер", "Инструктор"]
# Как в components/admin/admin-screen.tsx: группа-чип → её разделы. «События» есть и во вкладках, и в разделах — поэтому
# вкладки ищутся внизу экрана, а подписи разделов — выше нижнего меню.
GROUPS = [
    ("Решения", ["Решения"]),
    ("Люди", ["Команда", "Обзвон", "Онбординг", "Группы", "Доступ", "Заявки на инструкторство"]),
    ("Смены", ["Распред", "Распределение", "Лимиты", "День", "Отчёты", "Дисциплина", "Факт дня", "Статистика", "Аналитика"]),
    ("Деньги", ["Финансы", "Выплаты", "Фонд", "Сборы", "Подписки", "Выдача подписок"]),
    ("Карьера", ["LADDER", "LP", "Достижения"]),
    ("Продукты", ["Методички", "Цели", "События", "Дуэли", "Алиса", "Яндекс Плюс"]),   # подпись группы зависит от включённых продуктах: «Материалы и события» или «Продукты»
    ("Связь и настройки", ["Рассылка", "Точки", "Сети", "Настройки"]),
]
GROUP_ALIASES = {"Продукты": ["Продукты", "Материалы и события"]}

MIN_TAP = 24   # минимальная нажимаемая область по WCAG 2.2 (AA); эмблемы и чипы приложения по проекту 28 px

METRICS = f"""
() => {{
  const all = Array.from(document.querySelectorAll("body *"));
  let ell = 0; const small = [];
  for (const e of all) {{
    const r = e.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (e.children.length === 0 && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).textOverflow === "ellipsis") ell++;
    const isTap = e.tagName === "BUTTON" || e.tagName === "A" || e.getAttribute("role") === "button";
    if (isTap && (e.textContent || "").trim() && (r.height < {MIN_TAP} || r.width < {MIN_TAP}))
      small.push([Math.round(r.width), Math.round(r.height), (e.textContent || "").trim().slice(0, 30)]);
  }}
  return {{ wide: document.documentElement.scrollWidth, vw: window.innerWidth, ell: ell, small: small.slice(0, 12), n: all.length }};
}}
"""


def settle(page, ms=2000):
    page.wait_for_timeout(ms)
    page.mouse.move(0, 0)


def _click(page, name, zone):
    """Кнопка, чья подпись начинается с name (за ней может стоять счётчик: «Люди 1»), в нужной зоне экрана:
    «tab» — нижнее меню, «body» — выше него. False, если такой нет."""
    try:
        pat = re.compile(r"^" + re.escape(name) + r"(\s|\d|$)")
        loc = page.get_by_role("button", name=pat)
        try:
            loc.first.wait_for(timeout=800)      # раздел появляется после нажатия группы — чуть подождать, а не решить «нет»
        except Exception:
            return False
        for btn in loc.all()[:5]:
            box = btn.bounding_box()
            if not box:
                continue
            bottom = box["y"] > 640
            if (zone == "tab") == bottom:
                btn.click(timeout=2500)
                return True
    except Exception:
        pass
    return False


def click_tab(page, name):
    return _click(page, name, "tab")


def click_label(page, name):
    return _click(page, name, "body")


def open_stand(browser, who, theme="light"):
    """Открывает стенд за сотрудника/тренера/владельца (`who`), 390×844. Возвращает (контекст, страница, список ошибок).
    Заглушка стенда вместо telegram-web-app.js подставляется здесь: из контейнера без интернета страница иначе ждёт его 21 с."""
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="ru-RU")
    ctx.add_init_script(f'localStorage.setItem("vykhod-theme", "{theme}");')
    page = ctx.new_page()
    page.route("**/telegram-web-app.js*", lambda r: r.fulfill(status=200, body="", content_type="application/javascript"))
    errors = []
    page.on("console", lambda m: errors.append("console: " + m.text[:200]) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)[:200]))
    page.on("response", lambda r: errors.append(f"http {r.status}: {r.url}") if r.status >= 400 else None)
    page.goto(f"{BASE}/?as={who}", wait_until="load", timeout=60000)
    settle(page, 4000)
    return ctx, page, errors


def metrics(page):
    """Переполнение по горизонтали, подписи с многоточием, нажимаемые элементы меньше MIN_TAP px."""
    return page.evaluate(METRICS)


def snapshot(page, case, out, errors, ms=2000):
    """Ждёт ms, снимает экран <case>.png и записывает метрики и ошибки консоли в словарь out."""
    settle(page, ms)
    m = metrics(page)
    page.screenshot(path=f"{OUT}/{case}.png")
    out[case] = {**m, "errors": list(errors)}
    errors.clear()
    return out[case]


def report(out):
    """Сводка по всем экранам. Возвращает число экранов с проблемами (шире экрана, ошибки консоли, мелкие нажимаемые
    элементы); многоточие — справочно: у длинных имён и названий оно по проекту."""
    wide, errs, small, ell = [], [], {}, {}
    for case, m in out.items():
        if m["wide"] > m["vw"]:
            wide.append(f"{case} (+{m['wide'] - m['vw']} px)")
        for e in m["errors"]:
            errs.append(f"{case}: {e}")
        for w, h, text in m["small"]:
            key = f"{w}×{h} «{text}»"
            small[key] = small.get(key, 0) + 1
        if m["ell"]:
            ell[case] = m["ell"]
    print(f"Экранов: {len(out)}")
    print(f"Шире экрана (горизонтальная прокрутка): {len(wide)}" + (f" — {', '.join(wide[:8])}" if wide else ""))
    print(f"Ошибок консоли и упавших запросов: {len(errs)}")
    for e in errs[:8]:
        print(f"    {e}")
    print(f"Нажимаемые элементы меньше {MIN_TAP} px: {sum(small.values())}" + (f" — {', '.join(f'{k} ×{v}' for k, v in sorted(small.items(), key=lambda kv: -kv[1])[:10])}" if small else ""))
    print(f"Многоточие (справочно): на {len(ell)} экранах" + (f", больше всего: " + ", ".join(f"{c} {n}" for c, n in sorted(ell.items(), key=lambda kv: -kv[1])[:5]) if ell else ""))
    return len(wide) + len({e.split(':')[0] for e in errs}) + len({s for s in small})


def write_json(out, name="метрики.json"):
    import json
    with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


def sheets(cases, per_sheet=6, cols=3, scale=0.62):
    """Листы по per_sheet экранов (сетка cols), чтобы смотреть не по одному файлу: <NN>-лист.png."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", 15)
    except Exception:
        font = ImageFont.load_default()
    made = []
    for i in range(0, len(cases), per_sheet):
        chunk = cases[i:i + per_sheet]
        first = Image.open(os.path.join(OUT, f"{chunk[0]}.png"))
        w, h = int(first.width * scale), int(first.height * scale)
        rows = (len(chunk) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * (w + 8) + 8, rows * (h + 30) + 8), (235, 235, 235))
        draw = ImageDraw.Draw(sheet)
        for k, case in enumerate(chunk):
            img = Image.open(os.path.join(OUT, f"{case}.png")).convert("RGB").resize((w, h))
            x, y = 8 + (k % cols) * (w + 8), 8 + (k // cols) * (h + 30)
            draw.text((x, y), case[:34], fill=(20, 20, 20), font=font)
            sheet.paste(img, (x, y + 22))
        name = f"{i // per_sheet + 1:02d}-лист.png"
        sheet.save(os.path.join(OUT, name))
        made.append(name)
    return made


def walk_role(browser, who, theme, out, with_sections, want=lambda label: True):
    """Роль × тема: вкладки; для вкладки руководителя — группы и разделы (если with_sections). want отбирает вкладки
    и разделы по подписи (--only); вкладка руководителя открывается в любом случае, чтобы добраться до разделов."""
    ctx, page, errors = open_stand(browser, who, theme)
    opened = []
    for label in TABS:
        if label in opened or not click_tab(page, label):
            continue
        opened.append(label)
        if want(label):
            snapshot(page, f"{who}-{theme}-{label}", out, errors)
        if label in STAFF and with_sections:
            for group, sections in GROUPS:
                if not any(click_label(page, alias) for alias in GROUP_ALIASES.get(group, [group])):
                    continue
                settle(page, 500)
                for section in sections:
                    if not want(section):
                        continue
                    if not click_label(page, section) and not any(click_tab(page, label) and click_label(page, alias) and click_label(page, section) for alias in GROUP_ALIASES.get(group, [group])):
                        continue
                    snapshot(page, f"{who}-{theme}-{section}", out, errors)
    ctx.close()
    return opened
