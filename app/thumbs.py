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


async def _download(bot, file_id: str) -> tuple[bytes | None, str]:
    try:
        tg_file = await bot.get_file(file_id)
    except Exception as exc:  # noqa: BLE001 - Telegram отвечает разными типами
        return None, f"get_file_failed: {exc}"
    if not tg_file.file_path:
        return None, "no_file_path"

    url = f"https://api.telegram.org/file/bot{bot.token}/{tg_file.file_path}"
    try:
        timeout = aiohttp.ClientTimeout(total=30)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as response:
                if response.status != 200:
                    return None, f"http_{response.status}"
                data = await response.read()
    except Exception as exc:  # noqa: BLE001
        return None, f"download_failed: {exc}"

    if not data:
        return None, "empty_body"
    if len(data) > config.THUMB_MAX_BYTES:
        return None, f"too_big: {len(data)}"
    return data, "ok"


def _resize(raw: bytes, width: int) -> tuple[bytes | None, str]:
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
        return buffer.getvalue(), "ok"
    except Exception as exc:  # noqa: BLE001
        return None, f"resize_failed: {exc}"


async def fetch_thumb(
    bot, file: File, width: int = 320
) -> tuple[bytes | None, str]:
    """Вернуть (jpeg | None, reason). reason нужен для лога и тела 404."""
    width = _snap_width(width)
    path = _cache_path(file.id, width)

    if _is_fresh(path):
        return path.read_bytes(), "cache"

    if not can_preview(file):
        return None, f"not_previewable: {file.file_type}/{file.mime_type}"

    lock = _locks.setdefault(str(path), asyncio.Lock())
    async with lock:
        if _is_fresh(path):
            return path.read_bytes(), "cache"

        raw, reason = await _download(bot, file.telegram_file_id)
        if raw is None:
            return None, reason

        data, reason = await asyncio.to_thread(_resize, raw, width)
        if data is None:
            return None, reason

        try:
            config.THUMB_DIR.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(path.write_bytes, data)
        except OSError as exc:
            log.warning("thumb: cache write failed for %s: %s", path, exc)

        return data, "ok"


def drop_thumb_cache(file_id: int) -> None:
    """Убрать кэш превью удалённого файла."""
    for width in config.THUMB_WIDTHS:
        path = _cache_path(file_id, width)
        try:
            path.unlink()
        except OSError:
            pass
