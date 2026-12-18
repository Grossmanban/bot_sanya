"""Обзор стенда: роли × вкладки × разделы админки — снимки, метрики, листы по 6 экранов.
Запускается deploy/shots.sh внутри образа bot_sanya-check-shots:
    SHOTS_BASE=http://127.0.0.1:8090 SHOTS_OUT=/out SHOTS_ROLES=employee,trainer,owner[,admin] SHOTS_ONLY=<подписи через запятую>
    SHOTS_OPTS="[--dark|--both] [--full]" python /work/overview.py
"""
import os
import sys
import time

from standkit import open_stand, report, sheets, walk_role, write_json
from playwright.sync_api import sync_playwright

opts = set(os.environ.get("SHOTS_OPTS", "").split())
roles = [r for r in os.environ.get("SHOTS_ROLES", "employee,trainer,owner").split(",") if r]
only = [s.strip().lower() for s in os.environ.get("SHOTS_ONLY", "").split(",") if s.strip()]
themes = ["light", "dark"] if ("--both" in opts or "--full" in opts) else (["dark"] if "--dark" in opts else ["light"])
sections_for = set(roles) if "--full" in opts else {"owner"} & set(roles)   # по умолчанию разделы админки — у владельца
want = (lambda label: any(o in label.lower() for o in only)) if only else (lambda label: True)
os.makedirs(OUT := os.environ.get("SHOTS_OUT", "/out"), exist_ok=True)

t0 = time.time()
out = {}
with sync_playwright() as p:
    browser = p.chromium.launch(args=["--no-sandbox"])
    for who in roles:
        for theme in themes:
            opened = walk_role(browser, who, theme, out, who in sections_for, want)
            if not opened:
                print(f"  {who}: вкладок не найдено — у стенда нет такого человека? (admin — только при STAND_ADMIN=1)")
            print(f"  {who}/{theme}: вкладки {', '.join(opened)}; снято {len(out)} экранов, {int(time.time() - t0)} с")
    browser.close()
write_json(out)
print("Сводка по экранам:")
report(out)
made = sheets(list(out))
print(f"Листы (по 6 экранов): {', '.join(made)}")
print("OVERVIEW OK" if out else "OVERVIEW EMPTY")
sys.exit(0 if out else 1)
