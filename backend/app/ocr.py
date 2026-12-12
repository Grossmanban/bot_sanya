"""«Заполнить по фото» in the payout wizard (18.11): the accountant's photo → rows «name → rubles».

The photo goes to a vision model through an OpenAI-compatible endpoint (the customer's local opencode
server; OCR_BASE_URL/OCR_MODEL/OCR_API_KEY in .env — empty base URL turns the feature off). The model
returns a strict JSON, we clean it up (headers, «Итого», «тренерские» lines — ignored) and fuzzy-match
the names to the team (the wizard's network, when chosen). Nothing is saved: the owner confirms every
row in the app and commits the payout as usual — recognition only pre-fills the amounts.
"""

import asyncio
import base64
import difflib
import json
import logging
import re
import sqlite3
from urllib.parse import urlparse

import aiohttp

from . import permissions as perms
from . import services as svc
from .config import settings
from .services import ServiceError

log = logging.getLogger(__name__)

TIMEOUT = 120  # a vision model may think for a while on a big photo
POLL_EVERY = 2  # the opencode service answers through its inbox — we poll the session messages
STABLE_POLLS = 2  # 12.12: the answer is taken when it has stayed the same for so many polls in a row
MAX_ROWS = 100  # a sane report is a couple dozen lines; garbage guards the JSON size

PROMPT = (
    "Это фотография ведомости выплат. Найди ВСЕ строки с людьми и их суммами к выплате в рублях — "
    "по порядку сверху вниз, от первой до последней (последняя стоит прямо перед «Тренерские» или «Итого»). "
    "Верни ТОЛЬКО JSON-массив без пояснений, вида "
    '[{"name": "Фамилия Имя", "amount": 12345}] — один элемент на человека, имя как на фото (можно с инициалами), '
    "amount — целое число рублей без пробелов и символов. Игнорируй: шапку таблицы, нумерацию, колонку количества, "
    'строки «Итого»/«Всего», подписи и всё, что помечено как «тренерские» (комиссии тренеру). '
    "Важно: не пропускай ни одной строки с человеком, даже если у двух строк одинаковая фамилия, одинаковые числа "
    'или они стоят в самом низу; в каждой строке переписывай имя и фамилию именно этой строки. '
    'Если сумму в строке определить нельзя — всё равно верни строку с "amount": null. '
    "Перед ответом пересчитай строки с людьми на фото и проверь, что вернул столько же."
)

# double safety on top of the prompt: lines that are never a person's pay
DROP_RE = re.compile(r"тренерск|итого|всего|подпис|выплат\w*\s+всего|^итд$|период\b|ведомост", re.IGNORECASE)


def configured() -> bool:
    return bool(settings.ocr_base_url and settings.ocr_model)


async def _ask(data: bytes, mime: str, prompt: str = PROMPT) -> str:
    """The photo → the model's text reply, through whichever endpoint kind .env points at."""
    if not urlparse(settings.ocr_base_url).scheme.startswith("http"):
        raise ServiceError("OCR_BASE_URL должен быть http(s) адресом", 409, "ocr_bad_url")
    if settings.ocr_kind == "opencode":
        return await _ask_opencode(data, mime, prompt)
    return await _ask_openai(data, mime, prompt)


async def _ask_openai(data: bytes, mime: str, prompt: str = PROMPT) -> str:
    """One call to an OpenAI-compatible endpoint; any failure becomes a clear ServiceError."""
    payload = {
        "model": settings.ocr_model,
        "temperature": 0,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}},
            ],
        }],
    }
    headers = {"Authorization": f"Bearer {settings.ocr_api_key}"} if settings.ocr_api_key else {}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as session:
            async with session.post(settings.ocr_base_url + "/chat/completions", json=payload, headers=headers) as resp:
                body = await resp.text()
                if resp.status != 200:
                    raise ServiceError(f"Модель не ответила (HTTP {resp.status}): {body[:200]}", 502, "ocr_error")
                try:
                    return resp.json()["choices"][0]["message"]["content"]
                except (KeyError, IndexError, TypeError, aiohttp.ContentTypeError) as exc:
                    raise ServiceError("Модель ответила не так, как ждёт OpenAI-совместимый API", 502, "ocr_error") from exc
    except aiohttp.ClientError as exc:
        raise ServiceError(f"Распознавание недоступно: {exc.__class__.__name__}. Проверьте, что сервер модели запущен",
                           502, "ocr_unreachable") from exc


# ---------------------------------------------------------------- the local `opencode serve --service` API


async def _oc_request(method: str, path: str, body: dict | None = None) -> tuple[int, dict | list | None]:
    """One HTTP call to the opencode service (Basic auth: OCR_API_KEY = «user:password»)."""
    key = settings.ocr_api_key or ""
    user, _, password = key.partition(":")
    auth = aiohttp.BasicAuth(user or "opencode", password or key)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as session:
            async with session.request(method, settings.ocr_base_url + path, json=body, auth=auth) as resp:
                text = await resp.text()
                try:
                    return resp.status, json.loads(text) if text else None
                except json.JSONDecodeError:
                    return resp.status, {"raw": text[:200]}
    except aiohttp.ClientError as exc:
        raise ServiceError(f"Сервер opencode недоступен: {exc.__class__.__name__}. Проверьте, что он запущен",
                           502, "ocr_unreachable") from exc


def _assistant_text(messages: list) -> str:
    """The assistant replies' text parts of the session's message list (flat: {type, content[]})."""
    texts = []
    for msg in messages or []:
        if msg.get("type") != "assistant":
            continue
        texts += [p.get("text", "") for p in (msg.get("content") or []) if p.get("type") == "text"]
    return "\n".join(t for t in texts if t)


def _still_writing(messages: list) -> bool:
    """12.12: an assistant message gets `time.completed` when the model has finished it — until then the table
    may be only partly there (a message list without `time` is treated as complete, as the old clients send)."""
    return any(m.get("type") == "assistant" and isinstance(m.get("time"), dict) and m["time"].get("completed") is None
               for m in messages or [])


async def _ask_opencode(data: bytes, mime: str, prompt: str = PROMPT) -> str:
    """A throw-away session: attach the photo, ask, poll for the answer, delete the session."""
    status, made = await _oc_request("POST", "/api/session", {})
    session_id = (made or {}).get("data", {}).get("id") if isinstance(made, dict) else None
    if status != 200 or not session_id:
        raise ServiceError(f"opencode не создал сессию (HTTP {status})", 502, "ocr_error")
    try:
        provider, _, model = settings.ocr_model.partition("/")
        if provider and model:
            await _oc_request("POST", f"/api/session/{session_id}/model",
                              {"model": {"providerID": provider, "id": model}})
        status, _ = await _oc_request("POST", f"/api/session/{session_id}/prompt", {
            "text": prompt,
            "files": [{"uri": f"data:{mime};base64,{base64.b64encode(data).decode()}"}],
        })
        if status not in (200, 201, 202):
            raise ServiceError(f"opencode не принял запрос (HTTP {status})", 502, "ocr_error")
        waited, last, stable = 0, None, 0
        while waited < TIMEOUT:
            await asyncio.sleep(POLL_EVERY)
            waited += POLL_EVERY
            status, listed = await _oc_request("GET", f"/api/session/{session_id}/message")
            if status != 200 or not isinstance(listed, dict):
                continue
            data = listed.get("data")
            text = _assistant_text(data)
            # 12.12: the answer is taken only when the model has finished and the text has stopped changing —
            # a table written in several parts used to be caught after the first one, and the bottom rows of
            # the sheet never reached the wizard
            if not text.strip() or _still_writing(data):
                continue
            if text == last:
                stable += 1
                if stable >= STABLE_POLLS:
                    return text
            else:
                last, stable = text, 0
        raise ServiceError("Модель не ответила за отведённое время — попробуйте ещё раз", 504, "ocr_timeout")
    finally:
        await _oc_request("DELETE", f"/api/session/{session_id}")


def _to_rubles(raw) -> int | None:
    """«1 200,50» / «1200.00 ₽» → int rubles (kopecks rounded); None when it isn't a number."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(round(raw))
    digits = re.sub(r"[^\d.,]", "", str(raw)).replace(",", ".")
    if not digits.strip("."):
        return None
    try:
        return int(round(float(digits)))
    except ValueError:
        return None


def _arrays(text: str) -> list[dict]:
    """Every JSON array of objects in the reply. 12.12: the reply is a join of all the model's text parts, and a
    table may come in several arrays (the model writes it in parts) — they are all taken, in order."""
    decoder, out, i = json.JSONDecoder(), [], 0
    while True:
        start = text.find("[", i)
        if start == -1:
            return out
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            i = start + 1
            continue
        if isinstance(value, list):
            out += [v for v in value if isinstance(v, dict)]
        i = max(end, start + 1)


def parse_report(reply: str) -> tuple[list[dict], list[str]]:
    """The model's text → ([{name, amount, no_amount}], dropped lines). Tolerates ```-fences, prose around the
    JSON and a table written in several arrays."""
    text = re.sub(r"```(?:json)?", "", reply)
    items = _arrays(text)
    if not items:
        # a bracket is there but no whole array — the reply was cut off or written not as a table
        raise ServiceError("Модель не вернула таблицу — попробуйте фото получше" if "[" not in text
                           else "Ответ модели не разобрать — попробуйте ещё раз", 422,
                           "ocr_no_json" if "[" not in text else "ocr_bad_json")
    if len(items) > MAX_ROWS:
        raise ServiceError("Ведомость выглядит неправдоподобно", 422, "ocr_bad_json")
    rows, dropped = [], []
    for item in items:
        name = " ".join(str(item.get("name") or "").split()) if isinstance(item, dict) else ""
        amount = _to_rubles(item.get("amount")) if isinstance(item, dict) else None
        if not name:
            continue
        if DROP_RE.search(name):
            dropped.append(name)
            continue
        # 12.12: a row whose sum the model couldn't read stays — the owner types it in the dialog; such a row
        # used to be thrown away together with the person
        rows.append({"name": name, "amount": amount if amount and amount > 0 else 0,
                     "no_amount": not (amount and amount > 0)})
    if not rows:
        raise ServiceError("На фото не нашлось строк с людьми и суммами", 422, "ocr_empty")
    return rows, dropped


# ---------------------------------------------------------------- matching names to the team


def _norm(s: str) -> str:
    return " ".join(s.lower().replace("ё", "е").split())


BY_NAME = 0.78  # matched by the first name under a differently spelled surname


def _score(text: str, first: str, last: str) -> float:
    """How well the photo's name fits the person. The report writes «Фамилия Имя» or «Фамилия И.»,
    the system stores «Имя Фамилия» — both orders and the surname-with-initials form count.
    The SURNAME is the key: it must match from its first letter (a fuzzy «Ливанов» never becomes «Иванов»)."""
    variants = {_norm(f"{first} {last}"), _norm(f"{last} {first}")}
    if _norm(text) in variants:
        return 1.0
    squeezed = re.sub(r"[^а-яa-z\d]", "", _norm(text))
    surname = re.sub(r"[^а-яa-z\d]", "", _norm(last))
    name = re.sub(r"[^а-яa-z]", "", _norm(first))
    if squeezed == surname + name[:1] or squeezed == surname + name:
        return 0.95  # «Селизнев М» / «Селизнев МА»
    if squeezed and squeezed == surname:
        return 0.85  # the surname alone — the caller decides if it is ambiguous
    # fuzzy: pick the word that looks most like the surname (from the same first letter), check the name too
    words = _norm(text).split()
    if not words or not surname:
        return 0.0

    def close(a: str, b: str) -> float:
        return difflib.SequenceMatcher(None, a, b).ratio()

    cand = max(words, key=lambda w: close(w, surname) if w[:1] == surname[:1] else -1.0)
    if not cand or cand[:1] != surname[:1]:
        return 0.0  # «Ливанов» never matches «Иванов»: wrong surname letter
    given = re.sub(r"[^а-яa-z]", "", next((w for w in words if w != cand), ""))
    if given and name:
        if given[0] != name[0]:
            return 0.0  # «Смирнов Андрей» is not «Смирнов Кирилл»
        if len(given) > 1 and close(given, name) < 0.6:
            return 0.0
    alike = close(cand, surname)
    if alike < 0.85:
        # 12.12: the sheet spells the surname differently («Галупина» in the accountant's file, «Галиуллина»
        # in the system) — the same first letter and the exact full first name still identify the person.
        # The score is its own: the dialog flags the pair, two such people leave the row unmatched.
        called = re.sub(r"[^а-яa-z]", "", (_norm(first).split() or [""])[0])  # «Имя» of «Имя Отчество»
        return BY_NAME if alike >= 0.6 and len(given) > 1 and given == called else 0.0
    return 0.8  # close enough — the dialog still shows the pair to the owner


def match_rows(conn: sqlite3.Connection, rows: list[dict], network_id: int | None) -> list[dict]:
    """Attach the best candidate (and alternatives for the picker) to every recognized row."""
    people = [u for u in svc.list_users(conn) if u["account_state"] != "blocked" and not u["hidden_at"]]
    if network_id is not None:
        people = [u for u in people if u["network_id"] == network_id]
    out = []
    for row in rows:
        ranked = sorted(((_score(row["name"], u["first_name"], u["last_name"]), u) for u in people),
                        key=lambda x: x[0], reverse=True)
        best = ranked[0] if ranked else None
        matched = bool(best and best[0] >= 0.75)
        if matched and best[0] == 0.85 and sum(1 for s, u in ranked[:4] if s == 0.85 and u["last_name"] == best[1]["last_name"]) > 1:
            matched = False  # «Смирнов» alone with two Смирновs in the team — the owner picks
        if matched and best[0] == BY_NAME and sum(1 for s, u in ranked[:4] if s == BY_NAME) > 1:
            matched = False  # two people fit by the first name under a different surname — the owner picks
        alts = [{"user_id": u["id"], "name": svc.full_name(u)} for _, u in ranked[:4]]
        if matched:
            alts = [a for a in alts if a["user_id"] != best[1]["id"]]
        out.append({
            **row,
            "text": row["name"],
            "matched": matched,
            "by_name": bool(matched and best[0] == BY_NAME),
            "user_id": best[1]["id"] if best and matched else None,
            "name": svc.full_name(best[1]) if best and matched else None,
            "role": perms.role_of(best[1]) if best and matched else None,
            "alternatives": alts[:2],  # options for the manual picker
        })
    return out


async def parse_photo(conn: sqlite3.Connection, data: bytes, mime: str, network_id: int | None) -> dict:
    """The whole «photo → rows matched to the team» — nothing is written to the database."""
    if not configured():
        raise ServiceError("Распознавание не настроено: задайте OCR_BASE_URL и OCR_MODEL в .env", 409, "ocr_not_configured")
    rows, dropped = parse_report(await _ask(data, mime))
    out = match_rows(conn, rows, network_id)
    # 12.12: what the model saw and whom it didn't recognise — the line to look at when «на фото людей больше»
    log.info("payout photo: rows %d, matched %d, without a sum %d, not matched: %s", len(out),
             sum(r["matched"] for r in out), sum(bool(r.get("no_amount")) for r in out),
             "; ".join(r["text"] for r in out if not r["matched"]) or "—")
    return {"rows": out, "dropped": dropped}


# ---------------------------------------------------------------- 10.12: скриншоты качества для карьеры (LADDER)

CAREER_PROMPT = (
    "Это скриншот таблицы качества работы сотрудников за период. Найди строки с людьми. "
    "Верни ТОЛЬКО JSON-массив без пояснений, вида "
    '[{"name": "Фамилия И.", "done": 30, "published": 28, "quality": 96.5}] — один элемент на человека: '
    "name — фамилия и имя или инициал как на скриншоте; done — целое «сделано»; published — целое «опубликовано»; "
    "quality — процент качества числом (100 = идеально), если колонки качества нет — null. "
    "Игнорируй шапку таблицы, нумерацию, строки «Итого»/«Всего» и подписи. "
    "Если строку человека разобрать нельзя — не включай её."
)


def parse_career_report(reply: str) -> tuple[list[dict], list[str]]:
    """Ответ модели → строки {name, done, published, quality}; качество может отсутствовать (None)."""
    text = re.sub(r"```(?:json)?", "", reply)
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        raise ServiceError("Модель не вернула таблицу — попробуйте скриншот получше", 422, "ocr_no_json")
    try:
        items = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ServiceError("Ответ модели не разобрать — попробуйте ещё раз", 422, "ocr_bad_json") from exc
    if not isinstance(items, list) or len(items) > MAX_ROWS:
        raise ServiceError("Таблица выглядит неправдоподобно", 422, "ocr_bad_json")
    rows, dropped = [], []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = " ".join(str(item.get("name") or "").split())
        done, published = _to_rubles(item.get("done")), _to_rubles(item.get("published"))
        if not name or done is None or published is None or done < 0 or published < 0:
            continue
        if DROP_RE.search(name):
            dropped.append(name)
            continue
        q = item.get("quality")
        quality = None
        if isinstance(q, (int, float)) and not isinstance(q, bool):
            quality = float(q)
        elif isinstance(q, str):
            digits = re.sub(r"[^\d.,]", "", q).replace(",", ".")
            try:
                quality = float(digits)
            except ValueError:
                quality = None
        if quality is not None and not 0 <= quality <= 100:
            quality = None
        rows.append({"name": name, "done": done, "published": published, "quality": quality})
    if not rows:
        raise ServiceError("На скриншоте не нашлось строк с людьми и объёмами", 422, "ocr_empty")
    return rows, dropped


def merge_career_rows(per_photo: list[list[dict]]) -> list[dict]:
    """Один человек на нескольких скриншотах — одна строка: объёмы складываются,
    качество — среднее взвешенное по опубликованному (без опубликованного — простое среднее)."""
    by_name: dict[str, dict] = {}
    for rows in per_photo:
        for r in rows:
            key = _norm(r["name"])
            cur = by_name.get(key)
            if cur is None:
                by_name[key] = {**r, "_q_sum": (r["quality"] or 0) * (r["published"] or 0),
                                "_q_w": r["published"] or 0, "_q_n": 1 if r["quality"] is not None else 0,
                                "_q_plain": r["quality"] or 0}
                continue
            cur["done"] += r["done"]
            cur["published"] += r["published"]
            if r["quality"] is not None:
                cur["_q_sum"] += r["quality"] * (r["published"] or 0)
                cur["_q_w"] += r["published"] or 0
                cur["_q_n"] += 1
                cur["_q_plain"] += r["quality"]
    out = []
    for cur in by_name.values():
        q = None
        if cur["_q_n"]:
            q = round(cur["_q_sum"] / cur["_q_w"], 2) if cur["_q_w"] else round(cur["_q_plain"] / cur["_q_n"], 2)
        out.append({"name": cur["name"], "done": cur["done"], "published": cur["published"], "quality": q})
    return out


async def parse_career_photos(conn: sqlite3.Connection, photos: list[tuple[bytes, str]],
                              network_id: int | None) -> dict:
    """1–3 скриншота → строки, сопоставленные с командой; ничего не пишется в базу."""
    if not configured():
        raise ServiceError("Распознавание не настроено: задайте OCR_BASE_URL и OCR_MODEL в .env", 409, "ocr_not_configured")
    if not photos or len(photos) > 3:
        raise ServiceError("Приложите от одного до трёх скриншотов", 422, "bad_photos")
    per_photo, dropped = [], []
    for data, mime in photos:
        rows, drop = parse_career_report(await _ask(data, mime, CAREER_PROMPT))
        per_photo.append(rows)
        dropped += drop
    return {"rows": match_rows(conn, merge_career_rows(per_photo), network_id), "dropped": dropped}
