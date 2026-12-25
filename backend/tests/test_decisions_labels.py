"""§27 «Решения»: the Mini App list shows the same keys, words and order as the bot's /pending
(app.pending.KEYS / LABELS), and every count has the section and the tab where it is decided — a new count
added on the server must not silently miss the app.

25.12 (ТЗ «Меньше кнопок»): both live in the map of the panel, frontend/src/lib/admin-nav.ts — it is loaded
with the staff screen only; before they were PENDING_LABELS and SECTION_COUNTS in lib/pending.ts, which the
first load of the app carried."""

import re
from pathlib import Path

from app import pending

NAV_TS = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "admin-nav.ts"


def test_decisions_list_matches_server_counts():
    src = NAV_TS.read_text(encoding="utf-8")
    block = src.split("export const PENDING_LABELS", 1)[1].split("];", 1)[0]
    pairs = re.findall(r'\["(\w+)", "([^"]+)"\]', block)
    assert [k for k, _ in pairs] == list(pending.KEYS)
    assert {k: v for k, v in pairs} == {k: pending.LABELS[k] for k in pending.KEYS}


def test_every_count_has_a_section():
    src = NAV_TS.read_text(encoding="utf-8")
    block = src.split("export const ADMIN_SECTIONS", 1)[1].split("\n];", 1)[0]
    # `count: [...]` of a section and of its tabs; `also: [...]` — decided there quietly, without the chip's badge
    listed = re.findall(r"(?:count|also)\s*:\s*\[([^\]]*)\]", block)
    mapped = {k for part in listed for k in re.findall(r'"(\w+)"', part)}
    assert set(pending.KEYS) <= mapped
