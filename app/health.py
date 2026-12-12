"""Проверка доступности файлов в Telegram.

`get_file` — самый дешёвый способ узнать, жив ли `file_id`. Но Bot API
отдаёт метаданные только для файлов до 20 МБ, поэтому крупные файлы
помечаются как «не проверено» и статус им не портится.

Ошибки делятся на три класса: ok, broken (постоянная) и retry
(сеть, флуд-лимит, сервер) — последние статус не трогают.
"""

import asyncio
import logging
from collections import Counter
from datetime import datetime

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from sqlalchemy import select

from app import config
from app.database import async_session
from app.models import File

log = logging.getLogger(__name__)

# Ошибки, означающие, что ссылка на файл больше не работает.
BROKEN_MARKERS = (
    "wrong file identifier",
    "file_id_invalid",
    "file identifier",
    "file reference",
)

# Ошибки, при которых проверить нельзя, но файл не обязательно битый.
UNVERIFIABLE_MARKERS = ("file is too big",)

# Небольшая пауза между запросами: get_file упирается в общий лимит бота.
REQUEST_PAUSE = 0.05


async def probe(bot, telegram_file_id: str, file_size: int | None) -> str:
    """Вернуть ok / broken / unverified / retry."""
    if file_size and file_size > config.CHECK_MAX_BYTES:
        return "unverified"

    try:
        await bot.get_file(telegram_file_id)
        return "ok"
    except TelegramRetryAfter:
        return "retry"
    except (TelegramNetworkError, TelegramServerError, asyncio.TimeoutError):
        return "retry"
    except TelegramBadRequest as exc:
        text = str(exc).lower()
        if any(marker in text for marker in UNVERIFIABLE_MARKERS):
            return "unverified"
        if any(marker in text for marker in BROKEN_MARKERS):
            return "broken"
        log.info("check: unclassified bad request for %s: %s", telegram_file_id, exc)
        return "retry"
    except Exception as exc:  # noqa: BLE001
        log.info("check: unexpected error for %s: %s", telegram_file_id, exc)
        return "retry"


async def check_file(bot, session, file_record: File) -> str:
    """Проверить один файл и обновить его статус в сессии."""
    outcome = await probe(bot, file_record.telegram_file_id, file_record.file_size)

    if outcome == "ok":
        file_record.status = "ok"
        file_record.last_checked_at = datetime.utcnow()
    elif outcome == "broken":
        file_record.status = "broken"
        file_record.last_checked_at = datetime.utcnow()

    return outcome


async def check_batch(bot, limit: int | None = None) -> dict[str, int]:
    """Проверить порцию файлов, начиная с самых давно проверенных."""
    limit = limit or config.CHECK_BATCH
    stats: Counter[str] = Counter()

    async with async_session() as session:
        result = await session.execute(
            select(File)
            .order_by(File.last_checked_at.asc().nulls_first(), File.id)
            .limit(limit)
        )
        files = result.scalars().all()

        for file_record in files:
            outcome = await check_file(bot, session, file_record)
            stats[outcome] += 1
            if outcome != "unverified":
                await asyncio.sleep(REQUEST_PAUSE)

        await session.commit()

    return dict(stats)


async def checker_loop(bot) -> None:
    """Фоновая задача: порция проверок раз в CHECK_INTERVAL_HOURS."""
    await asyncio.sleep(config.CHECK_STARTUP_DELAY)
    while True:
        try:
            stats = await check_batch(bot)
            log.info("check: batch finished %s", stats or "empty")
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("check: batch failed")

        await asyncio.sleep(config.CHECK_INTERVAL_HOURS * 3600)
