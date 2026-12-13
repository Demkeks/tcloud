import logging
from datetime import timezone

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.types import KeyboardButton, Message, WebAppInfo
from aiogram.utils.keyboard import ReplyKeyboardBuilder
from sqlalchemy import select

from app import config
from app.database import async_session
from app.models import File, Folder, User

log = logging.getLogger(__name__)

router = Router()


class WhitelistMiddleware(BaseMiddleware):
    """Пускает дальше только разрешённых пользователей.

    Пустой ALLOWED_USER_IDS означает «доступ открыт всем» — это режим
    первого запуска, в логе будет предупреждение.
    """

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user is not None and not config.is_allowed(user.id):
            log.info("whitelist: ignored update from %s", user.id)
            return None
        return await handler(event, data)


router.message.outer_middleware(WhitelistMiddleware())


async def _ensure_user(session, message: Message) -> User:
    result = await session.execute(
        select(User).where(User.id == message.from_user.id)
    )
    user = result.scalar_one_or_none()
    if not user:
        user = User(
            id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        session.add(user)
        await session.flush()
    return user


async def _ensure_root(session, user: User) -> Folder:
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
    return root


@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot):
    async with async_session() as session:
        user = await _ensure_user(session, message)
        await _ensure_root(session, user)
        await session.commit()

    builder = ReplyKeyboardBuilder()
    if config.WEBAPP_URL:
        builder.add(
            KeyboardButton(
                text="Открыть TCloud",
                web_app=WebAppInfo(url=config.WEBAPP_URL),
            )
        )
    else:
        builder.add(KeyboardButton(text="Открыть TCloud"))

    await message.answer(
        "Добро пожаловать в TCloud! 📁\n"
        "Присылайте картинки и небольшие документы — я сохраню их в каталоге.\n"
        "В каталоге можно смотреть превью, ставить теги, раскладывать по папкам "
        "и отправлять файлы обратно в чат.",
        reply_markup=builder.as_markup(resize_keyboard=True),
    )


def _timestamp_name(message: Message, ext: str) -> str:
    """Имя по времени отправки, всегда в UTC — с явной пометкой.

    Время сервера и часовой пояс пользователя не совпадают, поэтому
    локальное время в имени всегда будет казаться «неправильным».
    UTC с суффиксом читается однозначно: 2026-12-13 10-24-51 UTC.jpg
    """
    moment = message.date
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    return f"{moment:%Y-%m-%d %H-%M-%S} UTC{ext}"


def _extract_file_info(message: Message):
    if message.photo:
        photo = message.photo[-1]
        return {
            "file_id": photo.file_id,
            "unique_id": photo.file_unique_id,
            "file_name": _timestamp_name(message, ".jpg"),
            "file_size": photo.file_size,
            "mime_type": "image/jpeg",
            "file_type": "photo",
        }

    if message.document:
        doc = message.document
        return {
            "file_id": doc.file_id,
            "unique_id": doc.file_unique_id,
            "file_name": doc.file_name or f"document_{doc.file_unique_id}",
            "file_size": doc.file_size,
            "mime_type": doc.mime_type,
            "file_type": "document",
        }

    if message.video:
        video = message.video
        return {
            "file_id": video.file_id,
            "unique_id": video.file_unique_id,
            "file_name": video.file_name or f"video_{video.file_unique_id}.mp4",
            "file_size": video.file_size,
            "mime_type": video.mime_type,
            "file_type": "video",
        }

    if message.audio:
        audio = message.audio
        return {
            "file_id": audio.file_id,
            "unique_id": audio.file_unique_id,
            "file_name": audio.file_name or f"audio_{audio.file_unique_id}.mp3",
            "file_size": audio.file_size,
            "mime_type": audio.mime_type,
            "file_type": "audio",
        }

    if message.voice:
        voice = message.voice
        return {
            "file_id": voice.file_id,
            "unique_id": voice.file_unique_id,
            "file_name": _timestamp_name(message, ".ogg"),
            "file_size": voice.file_size,
            "mime_type": voice.mime_type,
            "file_type": "audio",
        }

    if message.video_note:
        note = message.video_note
        return {
            "file_id": note.file_id,
            "unique_id": note.file_unique_id,
            "file_name": _timestamp_name(message, ".mp4"),
            "file_size": note.file_size,
            "mime_type": "video/mp4",
            "file_type": "video",
        }

    if message.sticker:
        sticker = message.sticker
        return {
            "file_id": sticker.file_id,
            "unique_id": sticker.file_unique_id,
            "file_name": _timestamp_name(message, ".webp"),
            "file_size": sticker.file_size,
            "mime_type": "image/webp",
            "file_type": "other",
        }

    if message.animation:
        animation = message.animation
        return {
            "file_id": animation.file_id,
            "unique_id": animation.file_unique_id,
            "file_name": animation.file_name
            or _timestamp_name(message, ".mp4"),
            "file_size": animation.file_size,
            "mime_type": animation.mime_type,
            "file_type": "other",
        }

    return None


@router.message(
    F.photo
    | F.document
    | F.video
    | F.audio
    | F.voice
    | F.video_note
    | F.sticker
    | F.animation
)
async def handle_file(message: Message, bot: Bot):
    info = _extract_file_info(message)
    if not info:
        await message.answer("Не удалось обработать этот файл.")
        return

    async with async_session() as session:
        user = await _ensure_user(session, message)
        root = await _ensure_root(session, user)

        duplicate = await session.execute(
            select(File).where(
                File.user_id == user.id, File.unique_key == info["unique_id"]
            )
        )
        if duplicate.scalar_one_or_none():
            await session.commit()
            await message.answer("ℹ️ Этот файл уже есть в TCloud.")
            return

        session.add(
            File(
                user_id=user.id,
                folder_id=root.id,
                telegram_file_id=info["file_id"],
                unique_key=info["unique_id"],
                message_id=message.message_id,
                file_name=info["file_name"],
                file_size=info["file_size"],
                mime_type=info["mime_type"],
                file_type=info["file_type"],
                caption=message.caption,
            )
        )
        await session.commit()

    await message.answer(f"✅ Сохранено: {info['file_name']}")
