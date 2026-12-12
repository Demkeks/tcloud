import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiohttp import web

from app import config
from app.bot import router
from app.db_migrate import migrate
from app.web import setup_web_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


async def main():
    if not config.BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN не задан. Создайте .env на основе .env.example")

    if not config.ALLOWED_USER_IDS:
        logging.warning(
            "ALLOWED_USER_IDS пуст — бот доступен любому пользователю Telegram"
        )

    await migrate()

    bot = Bot(token=config.BOT_TOKEN)

    dp = Dispatcher()
    dp.include_router(router)

    app = setup_web_app(bot)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", 8080)
    await site.start()

    print("=" * 50)
    print("TCloud запущен!")
    print(f"Каталог данных: {config.DATA_DIR}")
    print("Веб-сервер: http://0.0.0.0:8080")
    print("Бот: polling режим")
    print("=" * 50)

    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
