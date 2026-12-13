import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl

from aiohttp import web
from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select

from app import config
from app.database import async_session
from app.health import check_file
from app.models import File, FileTag, Folder, Tag, User
from app.thumbs import drop_thumb_cache, fetch_thumb

log = logging.getLogger(__name__)

BOT_TOKEN = config.BOT_TOKEN

# Максимальный возраст initData (сек). Telegram рекомендует 24 часа.
INIT_DATA_MAX_AGE = 24 * 60 * 60


def _to_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# токен для медиа
# --------------------------------------------------------------------------- #

# <img> не может отправить заголовок с initData, поэтому превью авторизуются
# короткоживущим токеном в query-строке. initData в URL не кладём: он живёт
# сутки и попадает в логи доступа.
MEDIA_TOKEN_TTL = 6 * 60 * 60


def _media_secret() -> bytes:
    return hmac.new(
        config.BOT_TOKEN.encode(), b"tcloud-media-token", hashlib.sha256
    ).digest()


def issue_media_token(user_id: int, ttl: int = MEDIA_TOKEN_TTL) -> str:
    expires = int(time.time()) + ttl
    payload = f"{user_id}.{expires}"
    signature = hmac.new(
        _media_secret(), payload.encode(), hashlib.sha256
    ).hexdigest()[:32]
    return f"{payload}.{signature}"


def verify_media_token(token: str) -> int | None:
    if not config.BOT_TOKEN:
        return None
    try:
        user_part, expires_part, signature = token.split(".")
        user_id, expires = int(user_part), int(expires_part)
    except (AttributeError, ValueError):
        return None
    if expires < time.time():
        return None
    expected = hmac.new(
        _media_secret(), f"{user_id}.{expires}".encode(), hashlib.sha256
    ).hexdigest()[:32]
    if not hmac.compare_digest(expected, signature):
        return None
    return user_id


def _data_check_string(params: dict, exclude: frozenset[str]) -> str:
    return "\n".join(
        f"{key}={params[key]}" for key in sorted(params) if key not in exclude
    )


def _sign(secret_key: bytes, data_check_string: str) -> str:
    return hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()


def validate_init_data(init_data: str) -> tuple[dict | None, str]:
    """Проверить initData Telegram.

    Возвращает (user, reason). reason — короткий код для лога и ответа API,
    чтобы 401 можно было расшифровать без догадок.

    Особенность: с Bot API 8.0 клиенты присылают поле `signature`, которое в
    data-check-string не входит. Порядок проверок: сначала по документации
    (без hash и signature), при неудаче — старый вариант (без одного hash),
    чтобы работать и со старыми клиентами.
    """
    try:
        params = dict(parse_qsl(init_data, keep_blank_values=True))
    except Exception:
        return None, "init_data_unparsable"

    hash_value = params.get("hash")
    if not hash_value:
        return None, "no_hash"
    if not BOT_TOKEN:
        return None, "no_bot_token"

    secret_key = hmac.new(
        b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256
    ).digest()

    candidates = (
        _data_check_string(params, frozenset({"hash", "signature"})),
        _data_check_string(params, frozenset({"hash"})),
    )
    if not any(
        hmac.compare_digest(_sign(secret_key, candidate), hash_value)
        for candidate in candidates
    ):
        return None, "bad_hash"

    # Подпись верна — теперь проверяем свежесть, иначе перехваченный
    # initData остаётся валидным навсегда.
    auth_date = _to_int(params.get("auth_date"))
    if auth_date is None:
        return None, "no_auth_date"
    skew = time.time() - auth_date
    if abs(skew) > INIT_DATA_MAX_AGE:
        return None, f"stale_auth_date({int(skew)}s)"

    user_json = params.get("user")
    if not user_json:
        return None, "no_user"

    try:
        return json.loads(user_json), "ok"
    except Exception:
        return None, "user_not_json"


async def get_user_id(request: web.Request) -> int | None:
    init_data = (
        request.headers.get("X-Telegram-Init-Data")
        or request.query.get("initData")
    )
    if not init_data:
        # Запрос от <img>: только короткоживущий токен.
        token = request.query.get("t")
        if token:
            user_id = verify_media_token(token)
            if user_id is None or not config.is_allowed(user_id):
                request["auth_reason"] = "bad_media_token"
                return None
            request["auth_reason"] = "media_token"
            return user_id
        request["auth_reason"] = "no_init_data"
        return None

    user, reason = validate_init_data(init_data)
    request["auth_reason"] = reason
    if not user:
        log.warning("auth failed (%s) from %s", reason, request.remote)
        return None

    user_id = _to_int(user.get("id"))
    if user_id is None:
        request["auth_reason"] = "no_user_id"
        return None
    if not config.is_allowed(user_id):
        request["auth_reason"] = "not_allowed"
        log.warning("auth denied: user %s отсутствует в ALLOWED_USER_IDS", user_id)
        return None
    return user_id


def unauthorized(request: web.Request) -> web.Response:
    return web.json_response(
        {
            "error": "unauthorized",
            "reason": request.get("auth_reason", "unknown"),
        },
        status=401,
    )


async def _ensure_user_and_root(session, user_id: int):
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        user = User(id=user_id)
        session.add(user)
        await session.flush()

    result = await session.execute(
        select(Folder)
        .where(Folder.user_id == user.id, Folder.parent_id.is_(None))
        .order_by(Folder.id)
        .limit(1)
    )
    root = result.scalars().first()
    if not root:
        root = Folder(user_id=user.id, name="Мои файлы", parent_id=None)
        session.add(root)
        await session.flush()

    return user, root


async def _load_folder(session, user_id: int, folder_id: int | None) -> Folder | None:
    if folder_id is None:
        return None
    result = await session.execute(
        select(Folder).where(Folder.id == folder_id, Folder.user_id == user_id)
    )
    return result.scalar_one_or_none()


async def _load_file(session, user_id: int, file_id: int | None) -> File | None:
    if file_id is None:
        return None
    result = await session.execute(
        select(File).where(File.id == file_id, File.user_id == user_id)
    )
    return result.scalar_one_or_none()


def _iso_utc(moment: datetime | None) -> str | None:
    """В БД хранится naive UTC, а браузер без суффикса 'Z' читает такие
    строки как локальное время. Отсюда сдвиг на часовой пояс."""
    if moment is None:
        return None
    return moment.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


def _file_json(file: File) -> dict:
    return {
        "id": file.id,
        "file_name": file.file_name,
        "file_size": file.file_size,
        "mime_type": file.mime_type,
        "file_type": file.file_type,
        "status": file.status,
        "folder_id": file.folder_id,
        "last_checked_at": _iso_utc(file.last_checked_at),
        "uploaded_at": _iso_utc(file.uploaded_at),
        "caption": file.caption,
        "tags": sorted(tag.name for tag in file.tags),
        "has_preview": file.file_type == "photo"
        or (file.mime_type or "").startswith("image/"),
    }


# --------------------------------------------------------------------------- #
# папки
# --------------------------------------------------------------------------- #


async def api_folders(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    async with async_session() as session:
        user, root = await _ensure_user_and_root(session, user_id)

        result = await session.execute(
            select(Folder).where(Folder.user_id == user.id).order_by(Folder.name)
        )
        folders = result.scalars().all()

        folders_map = {
            f.id: {
                "id": f.id,
                "name": f.name,
                "parent_id": f.parent_id,
                "children": [],
            }
            for f in folders
        }

        tree = []
        for folder in folders:
            if folder.parent_id is None:
                tree.append(folders_map[folder.id])
            elif folder.parent_id in folders_map:
                folders_map[folder.parent_id]["children"].append(
                    folders_map[folder.id]
                )

        return web.json_response({"folders": tree, "root_id": root.id})


async def api_create_folder(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    data = await request.json()
    name = str(data.get("name") or "").strip()[:255]
    if not name:
        return web.json_response({"error": "empty name"}, status=400)
    parent_id = _to_int(data.get("parent_id"))

    async with async_session() as session:
        user, root = await _ensure_user_and_root(session, user_id)

        # Корень — единственная папка с parent_id IS NULL, поэтому папки,
        # созданные «в корне», всё равно получают родителем root, а не None.
        actual_parent_id = root.id
        if parent_id is not None:
            parent = await _load_folder(session, user.id, parent_id)
            if not parent:
                return web.json_response(
                    {"error": "parent folder not found"}, status=404
                )
            actual_parent_id = parent.id

        new_folder = Folder(
            user_id=user.id, name=name, parent_id=actual_parent_id
        )
        session.add(new_folder)
        await session.commit()

        return web.json_response(
            {
                "id": new_folder.id,
                "name": new_folder.name,
                "parent_id": new_folder.parent_id,
            }
        )


async def _folder_subtree(session, user_id: int, root_id: int) -> list[Folder]:
    """Папка и все вложенные, без рекурсивных CTE — обход по уровням."""
    root = await _load_folder(session, user_id, root_id)
    if not root:
        return []

    found = [root]
    frontier = [root.id]
    while frontier:
        result = await session.execute(
            select(Folder).where(
                Folder.user_id == user_id, Folder.parent_id.in_(frontier)
            )
        )
        children = list(result.scalars().all())
        found.extend(children)
        frontier = [child.id for child in children]
    return found


async def api_delete_folder(request: web.Request):
    """Удалить папку.

    Без `force` папка удаляется только пустой — клиент сначала узнаёт счётчики.
    С `force: true` удаляется папка, все подпапки и все файлы в них.
    """
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    data = await request.json()
    folder_id = _to_int(data.get("folder_id"))
    force = bool(data.get("force"))
    if folder_id is None:
        return web.json_response({"error": "invalid folder_id"}, status=400)

    async with async_session() as session:
        user, root = await _ensure_user_and_root(session, user_id)

        folder = await _load_folder(session, user.id, folder_id)
        if not folder:
            return web.json_response({"error": "folder not found"}, status=404)
        if folder.id == root.id:
            return web.json_response(
                {"error": "Нельзя удалить корневую папку"}, status=400
            )

        subtree = await _folder_subtree(session, user.id, folder.id)
        subtree_ids = [item.id for item in subtree]

        files = list(
            (
                await session.execute(
                    select(File).where(
                        File.user_id == user.id,
                        File.folder_id.in_(subtree_ids),
                    )
                )
            )
            .scalars()
            .all()
        )

        if (files or len(subtree) > 1) and not force:
            return web.json_response(
                {
                    "error": "Папка не пустая",
                    "files": len(files),
                    "folders": len(subtree) - 1,
                    "requires_force": True,
                },
                status=400,
            )

        message_ids = [f.message_id for f in files if f.message_id]
        file_ids = [f.id for f in files]

        if file_ids:
            await session.execute(
                sa_delete(FileTag).where(FileTag.file_id.in_(file_ids))
            )
            await session.execute(sa_delete(File).where(File.id.in_(file_ids)))

        # Листья первыми: если включены внешние ключи, удаление родителя
        # раньше детей упадёт.
        for item in reversed(subtree):
            await session.execute(sa_delete(Folder).where(Folder.id == item.id))

        await session.commit()

    for file_id in file_ids:
        drop_thumb_cache(file_id)

    # Сообщения в Telegram удаляем по возможности; старые (48 ч) не удалятся.
    deleted_messages = 0
    bot = request.app["bot"]
    for message_id in message_ids:
        try:
            await bot.delete_message(user_id, message_id)
            deleted_messages += 1
        except Exception:  # noqa: BLE001
            pass

    log.info(
        "folder %s deleted by %s: файлов %s, папок %s, сообщений %s",
        folder_id,
        user_id,
        len(file_ids),
        len(subtree),
        deleted_messages,
    )

    return web.json_response(
        {
            "status": "deleted",
            "files": len(file_ids),
            "folders": len(subtree),
            "messages": deleted_messages,
        }
    )


# --------------------------------------------------------------------------- #
# файлы
# --------------------------------------------------------------------------- #


async def api_files(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    folder_id_param = request.query.get("folder_id")
    query = (request.query.get("q") or "").strip()
    tag = (request.query.get("tag") or "").strip()
    limit = _to_int(request.query.get("limit")) or config.DEFAULT_PAGE_SIZE
    limit = max(1, min(limit, config.MAX_PAGE_SIZE))
    offset = max(0, _to_int(request.query.get("offset")) or 0)

    async with async_session() as session:
        user, root = await _ensure_user_and_root(session, user_id)

        target_folder_id = root.id
        if folder_id_param:
            folder_id = _to_int(folder_id_param)
            if folder_id is None:
                return web.json_response({"error": "invalid folder_id"}, status=400)
            folder = await _load_folder(session, user.id, folder_id)
            if not folder:
                return web.json_response({"error": "folder not found"}, status=404)
            target_folder_id = folder.id

        conditions = [
            File.user_id == user.id,
            File.folder_id == target_folder_id,
        ]
        if query:
            conditions.append(File.file_name.ilike(f"%{query}%"))

        stmt = select(File)
        if tag:
            stmt = (
                stmt.join(FileTag, FileTag.file_id == File.id)
                .join(Tag, Tag.id == FileTag.tag_id)
                .where(Tag.user_id == user.id, Tag.name_key == tag.lower())
            )
        stmt = stmt.where(*conditions)

        total_result = await session.execute(
            select(func.count()).select_from(stmt.subquery())
        )
        total = total_result.scalar_one()

        result = await session.execute(
            stmt.order_by(File.uploaded_at.desc(), File.id.desc())
            .limit(limit)
            .offset(offset)
        )
        files = result.scalars().all()

        return web.json_response(
            {
                "files": [_file_json(f) for f in files],
                "current_folder_id": target_folder_id,
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": offset + len(files) < total,
            }
        )


async def api_move_file(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    data = await request.json()
    file_id = _to_int(data.get("file_id"))
    folder_id = _to_int(data.get("folder_id"))

    if file_id is None:
        return web.json_response({"error": "invalid file_id"}, status=400)

    async with async_session() as session:
        user, root = await _ensure_user_and_root(session, user_id)

        file_record = await _load_file(session, user.id, file_id)
        if not file_record:
            return web.json_response({"error": "file not found"}, status=404)

        actual_folder_id = root.id
        if folder_id is not None:
            folder = await _load_folder(session, user.id, folder_id)
            if not folder:
                return web.json_response(
                    {"error": "target folder not found"}, status=404
                )
            actual_folder_id = folder.id

        file_record.folder_id = actual_folder_id
        await session.commit()

        return web.json_response({"status": "ok"})


async def api_rename_file(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    data = await request.json()
    file_id = _to_int(data.get("file_id"))
    name = str(data.get("name") or "").strip()[:512]
    if not name:
        return web.json_response({"error": "empty name"}, status=400)

    async with async_session() as session:
        user, _ = await _ensure_user_and_root(session, user_id)

        file_record = await _load_file(session, user.id, file_id)
        if not file_record:
            return web.json_response({"error": "file not found"}, status=404)

        file_record.file_name = name
        await session.commit()

        return web.json_response({"status": "ok", "file_name": file_record.file_name})


async def api_delete_file(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    data = await request.json()
    file_id = _to_int(data.get("file_id"))
    if file_id is None:
        return web.json_response({"error": "invalid file_id"}, status=400)

    async with async_session() as session:
        user, _ = await _ensure_user_and_root(session, user_id)

        file_record = await _load_file(session, user.id, file_id)
        if not file_record:
            return web.json_response({"error": "file not found"}, status=404)

        message_id = file_record.message_id
        # Теги отвязываем через relationship (secondary), иначе ORM и явный
        # DELETE по file_tags конфликтуют при flush.
        file_record.tags.clear()
        await session.flush()
        await session.delete(file_record)
        await session.commit()

    # Сообщение в Telegram удаляем по возможности: старые сообщения
    # (лимит 48 часов) удалить нельзя, это нормально.
    if message_id:
        try:
            await request.app["bot"].delete_message(user_id, message_id)
        except Exception:  # noqa: BLE001
            pass

    return web.json_response({"status": "deleted"})


async def api_send_file(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    data = await request.json()
    file_id = _to_int(data.get("file_id"))

    if file_id is None:
        return web.json_response({"error": "invalid file_id"}, status=400)

    async with async_session() as session:
        # user_id обязателен: иначе перебором id можно вытянуть чужой файл.
        file_record = await _load_file(session, user_id, file_id)
        if not file_record:
            return web.json_response({"error": "file not found"}, status=404)

        bot = request.app["bot"]
        # Подпись не дублирует имя файла: у фото Telegram его и так не показывает,
        # а у документа имя видно под файлом. Показываем только то, что
        # пользователь сам написал при загрузке.
        caption = (file_record.caption or "").strip() or None
        try:
            if file_record.file_type == "photo":
                await bot.send_photo(
                    user_id,
                    photo=file_record.telegram_file_id,
                    caption=caption,
                )
            else:
                await bot.send_document(
                    user_id,
                    document=file_record.telegram_file_id,
                    caption=caption,
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("send failed for file %s: %s", file_record.id, exc)
            file_record.status = "broken"
            file_record.last_checked_at = datetime.utcnow()
            await session.commit()
            return web.json_response(
                {"error": "telegram rejected the file", "status": "broken"},
                status=502,
            )

        return web.json_response({"status": "sent"})


# --------------------------------------------------------------------------- #
# теги
# --------------------------------------------------------------------------- #


async def api_list_tags(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    async with async_session() as session:
        user, _ = await _ensure_user_and_root(session, user_id)

        count = func.count(FileTag.file_id)
        result = await session.execute(
            select(func.min(Tag.name), count)
            .join(FileTag, FileTag.tag_id == Tag.id)
            .where(Tag.user_id == user.id)
            .group_by(Tag.name_key)
            .order_by(count.desc(), func.min(Tag.name))
        )
        tags = [{"name": name, "count": total} for name, total in result.all()]

        return web.json_response({"tags": tags})


async def api_set_tags(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    data = await request.json()
    file_id = _to_int(data.get("file_id"))
    if file_id is None:
        return web.json_response({"error": "invalid file_id"}, status=400)

    raw_tags = data.get("tags") or []
    if not isinstance(raw_tags, list):
        return web.json_response({"error": "tags must be a list"}, status=400)

    names: list[str] = []
    seen: set[str] = set()
    for item in raw_tags:
        name = str(item).strip().lstrip("#").strip()[: config.MAX_TAG_LENGTH]
        key = name.lower()
        if not name or key in seen:
            continue
        seen.add(key)
        names.append(name)
        if len(names) >= config.MAX_TAGS_PER_FILE:
            break

    async with async_session() as session:
        user, _ = await _ensure_user_and_root(session, user_id)

        file_record = await _load_file(session, user.id, file_id)
        if not file_record:
            return web.json_response({"error": "file not found"}, status=404)

        resolved: list[Tag] = []
        for name in names:
            result = await session.execute(
                select(Tag).where(
                    Tag.user_id == user.id, Tag.name_key == name.lower()
                )
            )
            tag = result.scalar_one_or_none()
            if not tag:
                tag = Tag(user_id=user.id, name=name, name_key=name.lower())
                session.add(tag)
                await session.flush()
            resolved.append(tag)

        file_record.tags = resolved
        await session.commit()

        return web.json_response(
            {"status": "ok", "tags": sorted(t.name for t in resolved)}
        )


# --------------------------------------------------------------------------- #
# превью, здоровье, статика
# --------------------------------------------------------------------------- #


async def api_check_file(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    data = await request.json()
    file_id = _to_int(data.get("file_id"))
    if file_id is None:
        return web.json_response({"error": "invalid file_id"}, status=400)

    async with async_session() as session:
        file_record = await _load_file(session, user_id, file_id)
        if not file_record:
            return web.json_response({"error": "file not found"}, status=404)

        outcome = await check_file(request.app["bot"], session, file_record)
        await session.commit()

        return web.json_response(
            {
                "result": outcome,
                "status": file_record.status,
                "last_checked_at": _iso_utc(file_record.last_checked_at),
            }
        )


async def api_thumb(request: web.Request):
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)

    file_id = _to_int(request.match_info.get("file_id"))
    width = _to_int(request.query.get("w")) or 320

    async with async_session() as session:
        file_record = await _load_file(session, user_id, file_id)
        if not file_record:
            return web.json_response({"error": "file not found"}, status=404)

        data, reason = await fetch_thumb(
            request.app["bot"], file_record, width
        )
        if data is None:
            log.warning(
                "thumb unavailable for file %s (%s, %s байт): %s",
                file_record.id,
                file_record.mime_type,
                file_record.file_size,
                reason,
            )
            return web.json_response(
                {"error": "no preview", "reason": reason}, status=404
            )

    return web.Response(
        body=data,
        content_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )


async def api_media_token(request: web.Request):
    """Выдать токен для загрузки превью через <img>."""
    user_id = await get_user_id(request)
    if not user_id:
        return unauthorized(request)
    return web.json_response(
        {"token": issue_media_token(user_id), "ttl": MEDIA_TOKEN_TTL}
    )


async def api_health(request: web.Request):
    return web.json_response({"status": "ok"})


def _asset_version(name: str) -> int:
    """Версия статики по mtime: Telegram WebView иначе держит старый CSS."""
    try:
        return int((config.BASE_DIR / "webapp" / name).stat().st_mtime)
    except OSError:
        return 0


async def index(request: web.Request):
    html = (config.BASE_DIR / "webapp" / "index.html").read_text(encoding="utf-8")
    for asset in ("style.css", "app.js"):
        html = html.replace(
            f"/static/{asset}", f"/static/{asset}?v={_asset_version(asset)}"
        )
    return web.Response(
        text=html,
        content_type="text/html",
        headers={"Cache-Control": "no-cache"},
    )


@web.middleware
async def revalidate_static(request: web.Request, handler):
    response = await handler(request)
    if request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


def setup_web_app(bot: "Bot"):
    app = web.Application(middlewares=[revalidate_static])
    app["bot"] = bot

    app.router.add_get("/", index)
    app.router.add_get("/webapp", index)
    app.router.add_static(
        "/static/", path=config.BASE_DIR / "webapp", name="static"
    )

    app.router.add_get("/api/health", api_health)
    app.router.add_post("/api/media-token", api_media_token)
    app.router.add_get("/api/folders", api_folders)
    app.router.add_get("/api/files", api_files)
    app.router.add_get("/api/tags", api_list_tags)
    app.router.add_get("/api/files/{file_id}/thumb", api_thumb)
    app.router.add_post("/api/folders", api_create_folder)
    app.router.add_post("/api/folders/delete", api_delete_folder)
    app.router.add_post("/api/files/move", api_move_file)
    app.router.add_post("/api/files/rename", api_rename_file)
    app.router.add_post("/api/files/delete", api_delete_file)
    app.router.add_post("/api/files/send", api_send_file)
    app.router.add_post("/api/files/tags", api_set_tags)
    app.router.add_post("/api/files/check", api_check_file)

    return app
