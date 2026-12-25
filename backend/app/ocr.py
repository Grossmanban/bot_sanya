"""«Заполнить по фото» in the payout wizard (18.11): the accountant's photo → rows «name → rubles».

The photo goes to a vision model (OCR_BASE_URL/OCR_MODEL/OCR_API_KEY in .env — empty base URL turns the feature
off): either any OpenAI-compatible endpoint, or the bridge `opencode serve` on the server — OpenCode's free vision
models answer only to OpenCode itself (18.12: a direct call with the same key gets HTTP 429 «Free models work in
OpenCode»). The model returns a strict JSON, we clean it up (headers, «Итого», «тренерские» lines — ignored) and
fuzzy-match the names to the team (the wizard's network, when chosen). Nothing is saved: the owner confirms every
row in the app and commits the payout as usual — recognition only pre-fills the amounts.

18.12: OpenCode's free models have a usage limit (one for all of them), so the bot counts recognitions itself:
the wizard shows «N left before the pause», the last ones need a confirmation, at zero comes a pause with a
message to the owners — and the same photo again returns the earlier result without spending the limit.
"""

import asyncio
import base64
import difflib
import hashlib
import json
import logging
import re
import sqlite3
import time
from datetime import datetime
from urllib.parse import urlparse

import aiohttp

from . import app_settings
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


MIN_ATTEMPT = 15  # seconds: less is not enough for another model to even start answering


def _models() -> list[str]:
    """18.12: OCR_MODEL may list several models (comma or semicolon separated; the first is the preferred one). The
    next one is tried when the previous refused, timed out or ran into the free usage limit — free models come and
    go («free for a limited time»), get locked to regions or think too long on a hard photo. OpenCode's free usage
    limit is one for all its free models (18.12, checked: six models refuse together), so switching never bypasses
    it; the owner is told at once either way."""
    return [m.strip() for m in re.split(r"[,;]\s*", settings.ocr_model or "") if m.strip()] or [""]


async def _ask(data: bytes, mime: str, prompt: str = PROMPT) -> str:
    """The photo → the model's text reply, through whichever endpoint kind .env points at. With several models in
    OCR_MODEL — model by model until one answers, within the same TIMEOUT the app waits for the photo."""
    if not urlparse(settings.ocr_base_url).scheme.startswith("http"):
        raise ServiceError("OCR_BASE_URL должен быть http(s) адресом", 409, "ocr_bad_url")
    ask = _ask_opencode if settings.ocr_kind == "opencode" else _ask_openai
    models = _models()
    # the Mini App gives up at TIMEOUT: one model gets all of it, a chain shares it (10 s kept for the round trip)
    deadline = time.monotonic() + TIMEOUT - (10 if len(models) > 1 else 0)
    share = TIMEOUT if len(models) == 1 else TIMEOUT // len(models)
    failed = []
    for model in models:
        budget = min(share, deadline - time.monotonic())
        if failed and budget < MIN_ATTEMPT:
            break  # no time left for another model — the owner gets what the previous ones said
        try:
            return await ask(data, mime, prompt, model, budget)
        except ServiceError as exc:
            if exc.code in ("ocr_unreachable", "ocr_limit"):
                raise  # the bridge itself is down, or the free usage is over for all the models: no point in going on
            failed.append((model.partition("/")[2] or model, exc))
    if len(failed) == 1:
        raise failed[0][1]  # a single model — its own error, as before the chain
    limits = [exc for _, exc in failed if exc.code == "ocr_limit"]
    last = limits[0] if limits else failed[-1][1]
    tried = "; ".join(f"{name}: {exc.message}" for name, exc in failed)
    raise ServiceError(f"Ни одна модель не ответила — {tried}"[:600], last.status, last.code, last.data)


async def _ask_openai(data: bytes, mime: str, prompt: str = PROMPT, model: str = "", budget: float = TIMEOUT) -> str:
    """One call to an OpenAI-compatible endpoint; any failure becomes a clear ServiceError."""
    payload = {
        "model": model or settings.ocr_model,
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
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=budget)) as session:
            async with session.post(settings.ocr_base_url + "/chat/completions", json=payload, headers=headers) as resp:
                body = await resp.text()
                if resp.status != 200:
                    raise ServiceError(f"Модель не ответила (HTTP {resp.status}): {body[:200]}", 502, "ocr_error")
                try:
                    return (await resp.json())["choices"][0]["message"]["content"]  # the reply is a coroutine here — awaited
                except (KeyError, IndexError, TypeError, ValueError, aiohttp.ContentTypeError) as exc:
                    raise ServiceError("Модель ответила не так, как ждёт OpenAI-совместимый API", 502, "ocr_error") from exc
    except aiohttp.ClientError as exc:
        raise ServiceError(f"Распознавание недоступно: {exc.__class__.__name__}. Проверьте, что сервер модели запущен",
                           502, "ocr_unreachable") from exc
    except asyncio.TimeoutError as exc:  # 18.12: the chain's time is up for this model
        raise ServiceError("Модель не ответила за отведённое время — попробуйте ещё раз", 504, "ocr_timeout") from exc


# ------------------------------------------------- the `opencode serve` bridge (the routes OpenCode's own terminal UI uses)

# 18.12: the bridge needs a current opencode (≥ 1.19). The 1.0.152 build of 16.12 no longer gets through to OpenCode:
# its session creation dies in a redirect loop before any key is checked, and its routes (`/api/session`, a prompt
# with a flat «text») are gone. The session gets a ready title (opencode would otherwise name it with a paid model),
# every permission denied and the tools switched off in the request: the model only reads the photo and answers —
# it never runs commands or reads files on the bridge's host.
OC_TITLE = "OCR"
OC_DENY_ALL = [{"permission": "*", "pattern": "*", "action": "deny"}]
OC_TOOLS_OFF = ("bash", "read", "glob", "grep", "edit", "write", "task", "webfetch", "todowrite", "websearch",
                "skill", "apply_patch", "question")
OC_SYSTEM = ("Ты распознаёшь таблицы на фотографиях для приложения учёта выплат. Отвечай ровно так, как просит "
             "пользователь: только текстом, без инструментов, вопросов и пояснений.")


async def _oc_request(method: str, path: str, body: dict | None = None,
                      timeout: float = TIMEOUT) -> tuple[int, dict | list | None]:
    """One HTTP call to the opencode service (Basic auth: OCR_API_KEY = «user:password»)."""
    key = settings.ocr_api_key or ""
    user, _, password = key.partition(":")
    auth = aiohttp.BasicAuth(user or "opencode", password or key)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
            async with session.request(method, settings.ocr_base_url + path, json=body, auth=auth) as resp:
                text = await resp.text()
                try:
                    return resp.status, json.loads(text) if text else None
                except json.JSONDecodeError:
                    return resp.status, {"raw": text[:200]}
    except aiohttp.ClientError as exc:
        raise ServiceError(f"Сервер opencode недоступен: {exc.__class__.__name__}. Проверьте, что он запущен",
                           502, "ocr_unreachable") from exc


def _messages(listed) -> list:
    """The session's messages: a bare list (opencode ≥ 1.19) or the 1.0.x {data: [...]} wrapper."""
    if isinstance(listed, dict):
        listed = listed.get("data")
    return listed if isinstance(listed, list) else []


def _assistants(messages: list) -> list[tuple[dict, list]]:
    """(info, parts) of every assistant message — {info, parts} (opencode ≥ 1.19) and the flat {type, content} of
    1.0.x: time and error sit in the same place in both."""
    out = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        if isinstance(msg.get("info"), dict):
            if msg["info"].get("role") == "assistant":
                out.append((msg["info"], msg.get("parts") or []))
        elif msg.get("type") == "assistant":
            out.append((msg, msg.get("content") or []))
    return out


def _assistant_text(messages: list) -> str:
    """The assistant replies' text parts of the session's message list."""
    texts = [p.get("text", "") for _, parts in _assistants(messages)
             for p in parts if isinstance(p, dict) and p.get("type") == "text"]
    return "\n".join(t for t in texts if t)


def _still_writing(messages: list) -> bool:
    """12.12: an assistant message gets `time.completed` when the model has finished it — until then the table
    may be only partly there (a message without `time` is treated as complete)."""
    return any(isinstance(info.get("time"), dict) and info["time"].get("completed") is None
               for info, _ in _assistants(messages))


def _failure(messages: list) -> str | None:
    """18.12: a failure as opencode reports it — the error of an assistant message (a model not available in the
    country, a refused key…). Such an answer never comes, so it is reported at once instead of waiting out the
    timeout; retryable provider errors are still waited out — opencode retries them itself."""
    for info, _ in _assistants(messages):
        err = info.get("error")
        if isinstance(err, dict) and err.get("name"):
            detail = err["data"].get("message") if isinstance(err.get("data"), dict) else ""
            return f"{err['name']}: {detail}" if detail else str(err["name"])
    return None


def _free_limit(states, session_id: str) -> dict | None:
    """18.12: OpenCode's free models have a usage limit. The bridge reports it as the session's status
    (`GET /session/status`: {type: retry, action: {reason: free_tier_limit, …, next: ms}}) and keeps silently
    retrying on its own — its next attempt comes tens of minutes later, so the owner is told at once."""
    state = states.get(session_id) if isinstance(states, dict) else None
    if not isinstance(state, dict) or state.get("type") != "retry":
        return None
    action = state.get("action")
    return state if isinstance(action, dict) and action.get("reason") == "free_tier_limit" else None


def _limit_error(state: dict) -> ServiceError:
    """429 ocr_limit for an exhausted free usage; `data.until` (epoch seconds) is when the bridge plans its next
    attempt — the pause in the counter lasts just as long."""
    text = "Лимит бесплатных моделей OpenCode исчерпан — распознавание временно недоступно, попробуйте позже"
    until = 0.0
    try:  # when the bridge plans its own next attempt — the bot's timezone, as the owners read it
        until = int(state.get("next")) / 1000
        text += f" (не раньше {datetime.fromtimestamp(until, tz=settings.tz).strftime('%H:%M')})"
    except (TypeError, ValueError, OSError, OverflowError):
        until = 0.0
    return ServiceError(text, 429, "ocr_limit", {"until": until})


async def _ask_opencode(data: bytes, mime: str, prompt: str = PROMPT, model: str = "",
                        budget: float = TIMEOUT) -> str:
    """A throw-away session: attach the photo, ask, poll for the answer — no longer than `budget` seconds
    (a chain of models shares TIMEOUT) — then delete the session."""
    status, made = await _oc_request("POST", "/session", {"title": OC_TITLE, "permission": OC_DENY_ALL})
    session_id = made.get("id") if isinstance(made, dict) else None
    if status != 200 or not session_id:
        raise ServiceError(f"opencode не создал сессию (HTTP {status})", 502, "ocr_error")
    try:
        body = {"system": OC_SYSTEM, "tools": dict.fromkeys(OC_TOOLS_OFF, False), "parts": [
            {"type": "text", "text": prompt},
            {"type": "file", "mime": mime, "filename": "photo.png" if mime == "image/png" else "photo.jpg",
             "url": f"data:{mime};base64,{base64.b64encode(data).decode()}"},
        ]}
        provider, _, name = model.partition("/")
        if provider and name:
            body["model"] = {"providerID": provider, "modelID": name}
        status, _ = await _oc_request("POST", f"/session/{session_id}/prompt_async", body)
        if status not in (200, 202, 204):
            raise ServiceError(f"opencode не принял запрос (HTTP {status})", 502, "ocr_error")
        waited, last, stable = 0, None, 0
        while waited < budget:
            await asyncio.sleep(POLL_EVERY)
            waited += POLL_EVERY
            status, listed = await _oc_request("GET", f"/session/{session_id}/message", timeout=budget)
            if status != 200:
                continue
            messages = _messages(listed)
            text = _assistant_text(messages)
            # 12.12: the answer is taken only when the model has finished and the text has stopped changing —
            # a table written in several parts used to be caught after the first one, and the bottom rows of
            # the sheet never reached the wizard
            if not text.strip() or _still_writing(messages):
                failed = _failure(messages)
                if failed:
                    raise ServiceError(f"Модель не смогла обработать фото ({failed[:200]})", 502, "ocr_error")
                if not text.strip():  # nothing is being written yet — maybe the free usage is over
                    _, states = await _oc_request("GET", "/session/status", timeout=budget)
                    limit = _free_limit(states, session_id)
                    if limit:
                        raise _limit_error(limit)
                continue
            if text == last:
                stable += 1
                if stable >= STABLE_POLLS:
                    return text
            else:
                last, stable = text, 0
        raise ServiceError("Модель не ответила за отведённое время — попробуйте ещё раз", 504, "ocr_timeout")
    finally:
        # 18.12: a model still writing must not outlive the request — stop it, then remove the session
        await _oc_request("POST", f"/session/{session_id}/abort")
        await _oc_request("DELETE", f"/session/{session_id}")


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
        ambiguous = False
        if matched and best[0] == 0.85 and sum(1 for s, u in ranked[:4] if s == 0.85 and u["last_name"] == best[1]["last_name"]) > 1:
            matched, ambiguous = False, True  # «Смирнов» alone with two Смирновs in the team — the owner picks
        if matched and best[0] == BY_NAME and sum(1 for s, u in ranked[:4] if s == BY_NAME) > 1:
            matched, ambiguous = False, True  # two people fit by the first name under a different surname — the owner picks
        alts = [{"user_id": u["id"], "name": svc.full_name(u)} for _, u in ranked[:4]]
        if matched:
            alts = [a for a in alts if a["user_id"] != best[1]["id"]]
        out.append({
            **row,
            "text": row["name"],
            "matched": matched,
            # 25.12 (ТЗ «Пешеходы» №10): matched=False из-за нескольких равных кандидатов — черновик замера
            # отличает «имя не нашлось» от «имя подходит нескольким»
            "ambiguous": ambiguous,
            "by_name": bool(matched and best[0] == BY_NAME),
            "user_id": best[1]["id"] if best and matched else None,
            "name": svc.full_name(best[1]) if best and matched else None,
            "role": perms.role_of(best[1]) if best and matched else None,
            "alternatives": alts[:2],  # options for the manual picker
        })
    return out


# --------------------------------- 18.12: the usage limit — the counter, the pause and the protection

DEFAULT_LIMIT = 10  # recognitions that fit into OpenCode's free usage before it locks (18.12, measured); OCR_LIMIT overrides
NOTICE_EVERY = 30 * 60  # our own counter ran out: «the pause has begun» reaches the owners at most this often
NOTICE_REFUSED_EVERY = 3 * 60 * 60  # …after OpenCode's refusal, whose lock is of unknown length — at most this often
NOTICE_PAUSE = 10 * 60  # …and only when the pause is at least this long
NOTICE_LATE = 30 * 60  # the pause ended while the bot was not running — «it's over» is still news within this time
# OpenCode's free usage is a bucket the service refills over hours; the lock is of unknown length (18.12: still
# closed after two hours of silence, seven hours after it had fallen) and the bridge's «next retry» is only its
# own wait, not the reset. So every next refusal in a row waits longer — the bridge's hour, then two, then four —
# and never longer than this; whether the lock is gone is found out by the scheduler (probe_lock), not by the owner.
REFUSAL_MAX = 4 * 60 * 60
CACHE_TTL = 30 * 60  # the same photo again within this time returns the earlier result — the limit is not spent
CACHE_MAX = 100
UNSPENT = ("ocr_unreachable", "ocr_bad_url")  # the model was never asked
USAGE_KEY = "ocr_usage"
PROBE_RETRY = 10 * 60  # the probe itself failed (the bridge is down, the model kept silent) — asked again this soon,
# then twice as late every time, so a model that never answers the blank picture is not asked every ten minutes
PROBE_PROMPT = "Ответь ровно одним словом: ок."
# the scheduler's probe of OpenCode's lock goes the same route as a photo: a blank 64×64 picture, nothing personal
PROBE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAAAAXNSR0IArs4c6QAAAARnQU1BAACxjwv8YQUAAAAJcEhZcwAA"
    "DsMAAA7DAcdvqGQAAAB6SURBVHhe7dAhAQAADITA9S/9M7SAM3hucg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2g"
    "Wg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWg2gWvIB2wNG0MOyE+Ga"
    "wwAAAABJRU5ErkJggg=="
)
_busy: dict[int, float] = {}  # user_id → when the in-flight mark expires by itself
_cache: dict[tuple[str, int | None], tuple[float, dict]] = {}
_probing = False  # the scheduler's probe of OpenCode's lock is running — one at a time


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def _recognitions(n: int) -> str:
    return f"{n} {_plural(n, 'распознавание', 'распознавания', 'распознаваний')}"


def _limit() -> int:
    """Recognitions per window; 0 — not counted. Unset (None): the measured free limit for the opencode bridge,
    nothing for other endpoints (a paid one has no such limit)."""
    set_limit = getattr(settings, "ocr_limit", None)
    if set_limit is None:
        return DEFAULT_LIMIT if getattr(settings, "ocr_kind", "openai") == "opencode" else 0
    return max(0, int(set_limit))


def _window() -> float:
    return 60 * (int(getattr(settings, "ocr_window_min", 60) or 60))


def _reserve() -> int:
    return max(0, int(getattr(settings, "ocr_reserve", 2) or 0))


def _hm(moment: float | None) -> str | None:
    return datetime.fromtimestamp(moment, tz=settings.tz).strftime("%H:%M") if moment else None


def _iso(moment: float | None) -> str | None:
    return datetime.fromtimestamp(moment, tz=settings.tz).isoformat(timespec="seconds") if moment else None


def _usage(conn: sqlite3.Connection) -> dict:
    """{spent: [when…], until: when the next attempt is allowed after OpenCode's refusal, refusals: refusals in a
    row, noticed / noticed_lock: when the owners were told of a pause / of such a lock last, pause_end: when the
    told pause ends by our clock, probe_at / probe_fails: when the scheduler may ask the model again and how many
    of its probes in a row failed} — kept in the app settings, so the counter and the pause survive a restart."""

    def num(value, default: float) -> float:
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default

    try:
        st = json.loads(app_settings.get_raw(conn, USAGE_KEY) or "null")
    except ValueError:
        st = {}
    st = st if isinstance(st, dict) else {}
    spent = st.get("spent")
    return {"spent": sorted(t for t in (spent if isinstance(spent, list) else []) if isinstance(t, (int, float))),
            "until": num(st.get("until"), 0.0), "refusals": int(num(st.get("refusals"), 0.0)),
            "noticed": num(st.get("noticed"), 0.0), "noticed_lock": num(st.get("noticed_lock"), 0.0),
            "pause_end": num(st.get("pause_end"), 0.0), "probe_at": num(st.get("probe_at"), 0.0),
            "probe_fails": int(num(st.get("probe_fails"), 0.0))}


def _save(conn: sqlite3.Connection, st: dict) -> None:
    app_settings.set_raw(conn, USAGE_KEY, json.dumps(st))


def _told(data: dict) -> float:
    """The moment the bridge plans its next attempt (epoch seconds, `data.until` of the error) — 0 when it named none."""
    try:
        return float(data.get("until") or 0)
    except (TypeError, ValueError):
        return 0.0


def _opencode() -> bool:
    return getattr(settings, "ocr_kind", "openai") == "opencode"


def _lock(st: dict, now: float) -> float:
    """The long lock after OpenCode's own refusal — only while the bridge is the recognizer: after a switch to
    another endpoint the old lock must not block it (19.12: the switch to Gemini left the previous lock in the
    base, and the wizard kept showing «OpenCode исчерпал лимит»)."""
    return st["until"] if _opencode() and st["until"] > now else 0.0


def _until(st: dict, now: float) -> float | None:
    """When the current pause ends: the one set after OpenCode's refusal — or, when the window is simply full,
    the moment its first place frees (the window is sliding)."""
    lock = _lock(st, now)
    if lock:
        return lock
    spent = [t for t in st["spent"] if t > now - _window()]
    return spent[0] + _window() if _limit() and len(spent) >= _limit() else None


def _view(conn: sqlite3.Connection, st: dict | None = None) -> dict:
    """What the app shows: how many recognitions are left before the pause, when the pause ends and whether it
    came from OpenCode's own refusal (`refused`; `left` is None when nothing is counted)."""
    limit, now = _limit(), time.time()
    st = _usage(conn) if st is None else st
    spent = [t for t in st["spent"] if t > now - _window()]
    refused = _lock(st, now) > 0
    until = _until(st, now)
    return {"limit": limit, "left": None if not limit else (0 if until else limit - len(spent)),
            "reserve": min(_reserve(), max(0, limit - 1)) if limit else 0, "paused": until is not None,
            "refused": refused, "until": _iso(until), "until_hm": _hm(until)}


def budget(conn: sqlite3.Connection) -> dict:
    return _view(conn)


def _pause_text(view: dict) -> str:
    if view["refused"]:  # the lock is OpenCode's, and only it knows how long it is
        return (f"OpenCode исчерпал лимит бесплатных моделей — распознавание закрыто, ближайшая попытка не раньше "
                f"{view['until_hm']}. Суммы можно вписать вручную")
    return f"Перерыв в распознавании до {view['until_hm']} — лимит распознаваний исчерпан. Суммы можно вписать вручную"


def _enter(conn: sqlite3.Connection, user_id: int | None, count: int = 1, confirm: bool = False) -> None:
    """Admits `count` recognitions — every check and the spend in one synchronous piece, so two photos sent at the
    same moment can't both take the last place: not during the pause, not the same person twice at once, and the
    last `reserve` ones only after the app asked for it (409 ocr_confirm)."""
    now = time.time()
    for uid, till in list(_busy.items()):
        if till <= now:
            del _busy[uid]  # the request is long over (the process outlived it) — the mark would stick otherwise
    if user_id is not None and user_id in _busy:
        raise ServiceError("Это фото уже распознаётся — дождитесь результата", 409, "ocr_busy")
    view = _view(conn)
    if view["paused"]:
        raise ServiceError(_pause_text(view), 429, "ocr_limit", {"ocr_budget": view})
    left = view["left"]
    if left is not None:  # None — nothing is counted: OpenCode's own refusal is the only limit
        if left < count:
            raise ServiceError(f"До перерыва осталось {_recognitions(left)} — на столько скриншотов не хватит. "
                               "Приложите меньше", 409, "ocr_limit", {"ocr_budget": view})
        rest = left - count
        if rest < view["reserve"] and not confirm:
            text = f"До перерыва осталось {_recognitions(left)}"
            if count > 1:
                text += f", а на эти скриншоты уйдёт {count}"
            text += (". После этого распознавание остановится до перерыва" if rest == 0
                     else f". После этого останется {_recognitions(rest)}")
            raise ServiceError(text, 409, "ocr_confirm", {"ocr_budget": view})
        st = _usage(conn)
        st["spent"] = [t for t in st["spent"] if t > now - _window()] + [now] * count
        _save(conn, st)
    if user_id is not None:
        _busy[user_id] = now + TIMEOUT + 30


def _give_back(conn: sqlite3.Connection, user_id: int | None, exc: ServiceError | None, unsent: int = 0) -> dict:
    """The request is over: the in-flight mark goes; the recognitions the model never saw come back; after
    OpenCode's own refusal (ocr_limit) nothing is asked till the pause ends — its word is the truth, ours was an
    estimate — and every next refusal in a row waits longer. Returns what is left."""
    _busy.pop(user_id, None)
    st, now = _usage(conn), time.time()
    if exc is not None and exc.code == "ocr_limit" and _opencode():
        row = st["refusals"] + 1  # an answered photo breaks the row
        wait = min(_window() * 2 ** (row - 1), REFUSAL_MAX)
        told = _told(exc.data)  # the bridge's own wait — taken into account, though it is not the reset either
        st["spent"], st["until"], st["refusals"] = [], max(st["until"], told, now + wait), row
        st["probe_fails"], st["probe_at"] = 0, 0.0  # the model answered about the lock: the next probe when this wait is over
    else:
        st["probe_fails"], st["probe_at"] = 0, 0.0
        if exc is None:
            st["refusals"], st["noticed_lock"] = 0, 0.0  # the limit lifted: a new lock will be news again
        elif unsent or exc.code in UNSPENT:
            back = unsent + (1 if exc.code in UNSPENT else 0)
            del st["spent"][-back:]
    st["spent"] = [t for t in st["spent"] if t > now - _window()]
    _save(conn, st)
    return _view(conn, st)


def pause_notice(conn: sqlite3.Connection) -> dict | None:
    """The pause began and it is long enough to matter, and the owners were not told about it just now (every
    half an hour for our counter, every three hours for the long lock after OpenCode's refusal) — the route turns
    the answer into a message to the owners."""
    st, now = _usage(conn), time.time()
    until = _until(st, now)
    if until is None or until - now < NOTICE_PAUSE:
        return None
    lock = _lock(st, now) > 0  # the long lock after OpenCode's refusal — or a pause of our own counter
    told = "noticed_lock" if lock else "noticed"
    if now - st[told] < (NOTICE_REFUSED_EVERY if lock else NOTICE_EVERY):
        return None
    st[told] = now
    st["pause_end"] = until  # when this pause ends by our clock — «it's over» is told once it has
    _save(conn, st)
    return _view(conn, st)


def pause_ended(conn: sqlite3.Connection) -> dict | None:
    """The scheduler's step: the pause of our own counter has ended and the owners were told of it — «it's over»
    is told once, and only soon after the end (a pause that ended hours ago, while the bot was down, is not news).
    After OpenCode's refusal the clock says nothing about the limit — there `probe_lock` finds out."""
    st, now = _usage(conn), time.time()
    end = st["pause_end"]
    if (st["refusals"] and _opencode()) or _until(st, now) is not None or not end or not end <= now < end + NOTICE_LATE:
        return None
    st["pause_end"], st["noticed"] = 0.0, 0.0
    _save(conn, st)
    return _view(conn, st)


def probe_due(conn: sqlite3.Connection) -> bool:
    """The scheduler's step: the pause after OpenCode's refusal is over by our estimate — time to ask the model
    whether the limit is really gone (`probe_lock`). One probe at a time: the claim is taken here."""
    global _probing
    st, now = _usage(conn), time.time()
    if _probing or not configured() or not _opencode() or not st["refusals"] or not 0 < st["until"] <= now or st["probe_at"] > now:
        return False
    _probing = True
    return True


async def probe_lock(conn: sqlite3.Connection) -> dict | None:
    """One small question to the same chain of models (a blank picture, nothing personal). Answered — the limit is
    gone: the lock is lifted, the probe counted as one recognition of the window like a photo, and what is left is
    returned for the owners' message (if they were told of the lock). Refused — the lock goes on as after a photo:
    the next attempt waits longer. The bridge down or the model silent — it says nothing about the limit; the
    question is asked again later (PROBE_RETRY, twice as late after every failure in a row)."""
    global _probing
    try:
        try:
            await _ask(PROBE_PNG, "image/png", PROBE_PROMPT)
        except ServiceError as exc:
            if exc.code == "ocr_limit":
                _give_back(conn, None, exc)
                return None
        except Exception:  # a bug, an unexpected shape of the bridge's answer — it says nothing about the limit either
            log.exception("the probe of OpenCode's lock failed")
        else:  # answered — the limit is gone
            st, now = _usage(conn), time.time()
            told = st["noticed_lock"] > 0
            st["until"], st["refusals"], st["pause_end"], st["noticed_lock"] = 0.0, 0, 0.0, 0.0
            st["probe_fails"], st["probe_at"] = 0, 0.0
            st["spent"] = [t for t in st["spent"] if t > now - _window()] + [now]
            _save(conn, st)
            return _view(conn, st) if told else None
        st = _usage(conn)  # not answered: the bridge is down or the model was silent — the next try later
        st["probe_fails"] += 1
        st["probe_at"] = time.time() + PROBE_RETRY * 2 ** min(st["probe_fails"] - 1, 6)
        _save(conn, st)
        return None
    finally:
        _probing = False


def _settle(conn: sqlite3.Connection, user_id: int | None, exc: BaseException, unsent: int = 0) -> None:
    """The request ended with an error: give back what was not spent (see _give_back) and, when it is the limit,
    hand the app the pause together with the error."""
    view = _give_back(conn, user_id, exc if isinstance(exc, ServiceError) else None, unsent)
    if isinstance(exc, ServiceError) and exc.code == "ocr_limit":
        exc.data = {"ocr_budget": view}


async def parse_photo(conn: sqlite3.Connection, data: bytes, mime: str, network_id: int | None,
                      user_id: int | None = None, confirm: bool = False, fresh: bool = False) -> dict:
    """The whole «photo → rows matched to the team» — nothing is written to the database (the usage counter
    aside). `user_id` — who asks (one photo of theirs at a time); `confirm` — the app asked before spending one
    of the last recognitions; `fresh` — ask the model even though this photo was recognized a minute ago."""
    if not configured():
        raise ServiceError("Распознавание не настроено: задайте OCR_BASE_URL и OCR_MODEL в .env", 409, "ocr_not_configured")
    key = (hashlib.sha256(data).hexdigest(), network_id)
    hit = _cache.get(key)
    if hit and not fresh and hit[0] > time.time():
        return {**hit[1], "cached": True, "ocr_budget": budget(conn)}  # the same photo again — on the house
    _enter(conn, user_id, confirm=confirm)
    try:
        rows, dropped = parse_report(await _ask(data, mime))
    except BaseException as exc:  # the mark must go even when the request is cancelled
        _settle(conn, user_id, exc)
        raise
    out = match_rows(conn, rows, network_id)
    view = _give_back(conn, user_id, None)
    for old, (till, _) in list(_cache.items()):
        if till <= time.time() or len(_cache) > CACHE_MAX:
            del _cache[old]  # the eldest results leave first
    _cache[key] = (time.time() + CACHE_TTL, {"rows": out, "dropped": dropped})
    # 12.12: what the model saw and whom it didn't recognise — the line to look at when «на фото людей больше»
    log.info("payout photo: rows %d, matched %d, without a sum %d, not matched: %s", len(out),
             sum(r["matched"] for r in out), sum(bool(r.get("no_amount")) for r in out),
             "; ".join(r["text"] for r in out if not r["matched"]) or "—")
    return {"rows": out, "dropped": dropped, "cached": False, "ocr_budget": view}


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
                              network_id: int | None, user_id: int | None = None, confirm: bool = False) -> dict:
    """1–3 скриншота → строки, сопоставленные с командой; ничего не пишется в базу. 18.12: каждый скриншот —
    такое же распознавание из общего лимита, что и фото ведомости."""
    if not configured():
        raise ServiceError("Распознавание не настроено: задайте OCR_BASE_URL и OCR_MODEL в .env", 409, "ocr_not_configured")
    if not photos or len(photos) > 3:
        raise ServiceError("Приложите от одного до трёх скриншотов", 422, "bad_photos")
    _enter(conn, user_id, count=len(photos), confirm=confirm)
    per_photo, dropped = [], []
    for i, (data, mime) in enumerate(photos):
        try:
            rows, drop = parse_career_report(await _ask(data, mime, CAREER_PROMPT))
        except BaseException as exc:  # the screenshots not sent yet are given back along with the mark
            _settle(conn, user_id, exc, unsent=len(photos) - i - 1)
            raise
        per_photo.append(rows)
        dropped += drop
    view = _give_back(conn, user_id, None)
    return {"rows": match_rows(conn, merge_career_rows(per_photo), network_id), "dropped": dropped, "ocr_budget": view}


# ---------------------------------------------------------------- 25.12 (ТЗ «Пешеходы» №10): замеры «имя → сколько сделано»

WORKCHECK_PROMPT = (
    "Это скриншот результата работы (игра или таблица): у людей указано, сколько единиц они сделали. "
    "Найди ВСЕ строки с людьми и их объёмами. Верни ТОЛЬКО JSON-массив без пояснений, вида "
    '[{"name": "Фамилия И.", "value": 20}] — один элемент на человека: name — как на скриншоте, '
    "value — целое число сделанных единиц. Игнорируй шапку, нумерацию, строки «Итого»/«Всего» и подписи. "
    'Если число в строке разобрать нельзя — верни строку с "value": null. '
    "Если строку человека разобрать нельзя — не включай её."
)


def parse_workcheck_report(reply: str) -> tuple[list[dict], list[str]]:
    """Ответ модели → строки {name, value}; объём может отсутствовать (None) — черновик без единиц."""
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
        if not name or DROP_RE.search(name):
            if name:
                dropped.append(name)
            continue
        value = _to_rubles(item.get("value"))
        if value is not None and value < 0:
            value = None
        rows.append({"name": name, "value": value})
    if not rows:
        raise ServiceError("На скриншоте не нашлось строк с людьми и объёмами", 422, "ocr_empty")
    return rows, dropped


async def parse_workcheck_photo(conn: sqlite3.Connection, data: bytes, mime: str, network_id: int | None,
                                user_id: int | None = None, confirm: bool = False) -> dict:
    """Один скриншот «имя → сколько сделано» → строки, сопоставленные с командой; ничего не пишется в базу —
    модуль workchecks решает, черновик это или сомнительное распознавание. То же распознавание из общего лимита,
    что у фото ведомости и карьерных скриншотов."""
    if not configured():
        raise ServiceError("Распознавание не настроено: задайте OCR_BASE_URL и OCR_MODEL в .env", 409, "ocr_not_configured")
    _enter(conn, user_id, count=1, confirm=confirm)
    try:
        rows, dropped = parse_workcheck_report(await _ask(data, mime, WORKCHECK_PROMPT))
    except BaseException as exc:  # the mark must go even when the request is cancelled
        _settle(conn, user_id, exc)
        raise
    view = _give_back(conn, user_id, None)
    return {"rows": match_rows(conn, rows, network_id), "dropped": dropped, "ocr_budget": view}
