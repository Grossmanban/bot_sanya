import os
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, existing env vars win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


ROOT = Path(__file__).resolve().parents[2]
_load_dotenv(ROOT / ".env")


def _parse_ids(raw: str) -> frozenset[int]:
    return frozenset(int(x) for x in raw.replace(";", ",").split(",") if x.strip())


def _int(name: str, default: int) -> int:
    """An integer setting; a non-number in .env falls back to the default instead of breaking the start."""
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _int_or_none(name: str) -> int | None:
    """An integer setting where «not set» and 0 mean different things; a non-number counts as not set."""
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else None
    except ValueError:
        return None


@dataclass(frozen=True)
class Settings:
    bot_token: str = field(default_factory=lambda: os.environ.get("BOT_TOKEN", ""))
    admin_ids: frozenset[int] = field(default_factory=lambda: _parse_ids(os.environ.get("ADMIN_IDS", "")))
    webapp_url: str = field(default_factory=lambda: os.environ.get("WEBAPP_URL", ""))
    db_path: str = field(default_factory=lambda: os.environ.get("DB_PATH", str(ROOT / "data" / "bot.db")))
    timezone: str = field(default_factory=lambda: os.environ.get("TIMEZONE", "Europe/Moscow"))
    # RUN_BOT=0 lets you run the API and Mini App locally without Telegram polling.
    run_bot: bool = field(default_factory=lambda: os.environ.get("RUN_BOT", "1") != "0")
    frontend_dist: str = field(default_factory=lambda: os.environ.get("FRONTEND_DIST", str(ROOT / "frontend" / "out")))
    # screenshots live in Telegram (file_id); this folder is only used when the bot is not running (local dev)
    media_dir: str = field(default_factory=lambda: os.environ.get("MEDIA_DIR", str(ROOT / "data" / "media")))
    # 18.11: «Заполнить по фото» in the payout wizard — a vision model behind a configured endpoint
    # (empty OCR_BASE_URL — the feature is off). OCR_KIND: "openai" — any OpenAI-compatible {base}/chat/completions;
    # "opencode" — the `opencode serve` bridge on the server (≥ 1.19, Basic auth; OpenCode's free vision models
    # answer only to OpenCode itself); OCR_MODEL "providerID/modelID" — or several, comma separated: the next
    # one is tried when the previous refused or did not answer in time.
    ocr_base_url: str = field(default_factory=lambda: os.environ.get("OCR_BASE_URL", "").rstrip("/"))
    ocr_model: str = field(default_factory=lambda: os.environ.get("OCR_MODEL", ""))
    ocr_api_key: str = field(default_factory=lambda: os.environ.get("OCR_API_KEY", ""))
    ocr_kind: str = field(default_factory=lambda: os.environ.get("OCR_KIND", "openai"))
    # 18.12: OpenCode's free models have a usage limit (one for all of them). The bot counts recognitions itself,
    # so the wizard can show «N left before the pause» and stop in time: OCR_LIMIT per OCR_WINDOW_MIN minutes
    # (unset — the measured free limit for the opencode bridge and no counting for other endpoints; 0 — no
    # counting for the bridge either, only OpenCode's own refusal); the last OCR_RESERVE ones go only after a
    # confirmation in the app.
    ocr_limit: int | None = field(default_factory=lambda: _int_or_none("OCR_LIMIT"))
    ocr_window_min: int = field(default_factory=lambda: _int("OCR_WINDOW_MIN", 60))
    ocr_reserve: int = field(default_factory=lambda: _int("OCR_RESERVE", 2))
    init_data_max_age: int = 24 * 3600

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


settings = Settings()
