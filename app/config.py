"""Единая точка чтения настроек из окружения.

Импортировать этот модуль можно безопасно: он сам подгружает .env,
поэтому остальные модули не должны читать os.getenv напрямую.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def _int_set(raw: str) -> frozenset[int]:
    values = set()
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            values.add(int(chunk))
        except ValueError:
            raise RuntimeError(
                f"ALLOWED_USER_IDS: {chunk!r} не является числом"
            ) from None
    return frozenset(values)


BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL") or None

DATA_DIR = Path(os.getenv("DATA_DIR") or BASE_DIR).expanduser().resolve()
DATABASE_URL = os.getenv("DATABASE_URL") or (
    f"sqlite+aiosqlite:///{DATA_DIR / 'tcloud.db'}"
)

# Пустое значение = доступ открыт всем (удобно на первом запуске).
ALLOWED_USER_IDS = _int_set(os.getenv("ALLOWED_USER_IDS", ""))

# --- превью ---
THUMB_DIR = DATA_DIR / "cache" / "thumbs"
THUMB_WIDTHS = (160, 320, 640)
THUMB_MAX_BYTES = 20 * 1024 * 1024  # лимит скачивания через Bot API
THUMB_TTL_SECONDS = 30 * 24 * 60 * 60

# --- ограничения каталога ---
MAX_TAGS_PER_FILE = 10
MAX_TAG_LENGTH = 32
DEFAULT_PAGE_SIZE = 48
MAX_PAGE_SIZE = 200

# --- проверка доступности файлов ---
# Bot API не отдаёт метаданные файлов больше 20 МБ, такие файлы
# помечаются как «не проверено», а статус не меняется.
CHECK_MAX_BYTES = 20 * 1024 * 1024
CHECK_ENABLED = os.getenv("CHECK_ENABLED", "1").lower() not in (
    "0",
    "false",
    "no",
    "off",
)
CHECK_INTERVAL_HOURS = float(os.getenv("CHECK_INTERVAL_HOURS", "6"))
CHECK_BATCH = int(os.getenv("CHECK_BATCH", "300"))
CHECK_STARTUP_DELAY = float(os.getenv("CHECK_STARTUP_DELAY", "120"))


def is_allowed(user_id: int | None) -> bool:
    if not ALLOWED_USER_IDS:
        return True
    return user_id in ALLOWED_USER_IDS
