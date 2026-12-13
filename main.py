import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.types import MenuButtonWebApp, WebAppInfo
from aiohttp import web

from app import config
from app.bot import router
from app.db_migrate import migrate
from app.health import checker_loop
from app.web import setup_web_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


async def install_menu_button(bot: Bot) -> None:
    """Поставить кнопку WebApp слева от поля ввода.

    Без этого шага приложение открывается только по reply-кнопке после
    /start. Ошибку не считаем фатальной: бот должен работать и без неё.
    """
    if not config.WEBAPP_URL:
        logging.warning("WEBAPP_URL не задан — меню-кнопка WebApp не установлена")
        return
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="TCloud",
                web_app=WebAppInfo(url=config.WEBAPP_URL),
            )
        )
        logging.info("меню-кнопка WebApp: %s", config.WEBAPP_URL)
    except Exception as exc:  # noqa: BLE001
        logging.error("не удалось поставить меню-кнопку: %s", exc)


async def main():
    if not config.BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN не задан. Создайте .env на основе .env.example")

    if not config.ALLOWED_USER_IDS:
        logging.warning(
            "ALLOWED_USER_IDS пуст — бот доступен любому пользователю Telegram"
        )

    await migrate()

    bot = Bot(token=config.BOT_TOKEN)
    await install_menu_button(bot)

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
    if config.CHECK_ENABLED:
        print(
            f"Проверка файлов: каждые {config.CHECK_INTERVAL_HOURS:g} ч "
            f"порциями по {config.CHECK_BATCH}"
        )
    print("=" * 50)

    checker = None
    if config.CHECK_ENABLED:
        checker = asyncio.create_task(checker_loop(bot))

    try:
        await dp.start_polling(bot)
    finally:
        if checker:
            checker.cancel()
            try:
                await checker
            except asyncio.CancelledError:
                pass
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
