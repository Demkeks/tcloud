"""Превью картинок: Telegram -> ресайз -> дисковый кэш.

Bot API отдаёт файл только через get_file + HTTP-скачивание, с лимитом
20 МБ. Поэтому превью делаем только для картинок в пределах лимита,
для остального фронт показывает иконку.
"""

import asyncio
import io
import logging
import time
from pathlib import Path

import aiohttp
from PIL import Image

from app import config
from app.models import File

log = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = 40_000_000

_locks: dict[str, asyncio.Lock] = {}


def _snap_width(width: int) -> int:
    return min(config.THUMB_WIDTHS, key=lambda w: abs(w - width))


def _cache_path(file_id: int, width: int) -> Path:
    return config.THUMB_DIR / f"{file_id}_{width}.jpg"


def _is_fresh(path: Path) -> bool:
    try:
        return time.time() - path.stat().st_mtime < config.THUMB_TTL_SECONDS
    except OSError:
        return False


def can_preview(file: File) -> bool:
    if file.file_type != "photo" and not (file.mime_type or "").startswith("image/"):
        return False
    if file.file_size and file.file_size > config.THUMB_MAX_BYTES:
        return False
    return True


async def _download(bot, file_id: str) -> bytes | None:
    try:
        tg_file = await bot.get_file(file_id)
    except Exception as exc:  # noqa: BLE001 - Telegram отвечает разными типами
        log.info("thumb: get_file failed for %s: %s", file_id, exc)
        return None
    if not tg_file.file_path:
        return None

    url = f"https://api.telegram.org/file/bot{bot.token}/{tg_file.file_path}"
    try:
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as response:
                if response.status != 200:
                    return None
                data = await response.read()
    except Exception as exc:  # noqa: BLE001
        log.info("thumb: download failed for %s: %s", file_id, exc)
        return None

    if len(data) > config.THUMB_MAX_BYTES:
        return None
    return data


def _resize(raw: bytes, width: int) -> bytes | None:
    try:
        image = Image.open(io.BytesIO(raw))
        image = image.convert("RGB")
        w, h = image.size
        if w > width:
            image = image.resize(
                (width, max(1, round(h * width / w))), Image.LANCZOS
            )
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=82, optimize=True)
        return buffer.getvalue()
    except Exception as exc:  # noqa: BLE001
        log.info("thumb: resize failed: %s", exc)
        return None


async def fetch_thumb(bot, file: File, width: int = 320) -> bytes | None:
    width = _snap_width(width)
    path = _cache_path(file.id, width)

    if _is_fresh(path):
        return path.read_bytes()

    if not can_preview(file):
        return None

    lock = _locks.setdefault(str(path), asyncio.Lock())
    async with lock:
        if _is_fresh(path):
            return path.read_bytes()

        raw = await _download(bot, file.telegram_file_id)
        if raw is None:
            return None

        data = await asyncio.to_thread(_resize, raw, width)
        if data is None:
            return None

        try:
            config.THUMB_DIR.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(path.write_bytes, data)
        except OSError as exc:
            log.warning("thumb: cache write failed for %s: %s", path, exc)

        return data
