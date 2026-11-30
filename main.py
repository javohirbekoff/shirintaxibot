import asyncio
import logging
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.exceptions import (
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation

from config import Config, load_config
from database import Database
from handlers import admin, driver, user
from middlewares.throttling import ThrottlingMiddleware
from services import TaxiServices

logger = logging.getLogger(__name__)


def create_dispatcher(config: Config, db: Database, services: TaxiServices) -> Dispatcher:
    dispatcher = Dispatcher(
        storage=MemoryStorage(),
        events_isolation=SimpleEventIsolation(),
        config=config,
        db=db,
        services=services,
    )
    # Rate-limit each update before it can queue behind the per-user FSM lock.
    dispatcher.update.outer_middleware.unregister(dispatcher.fsm)
    dispatcher.update.outer_middleware(ThrottlingMiddleware())
    dispatcher.update.outer_middleware(dispatcher.fsm)
    dispatcher.include_routers(admin.router, user.router, driver.router)
    return dispatcher


async def connect_to_telegram(bot: Bot) -> None:
    delay = 2
    logger.info("Telegram API bilan ulanish tekshirilmoqda.")
    while True:
        try:
            async with asyncio.timeout(10):
                await bot.me()
                await bot.delete_webhook(drop_pending_updates=False)
            return
        except TelegramUnauthorizedError:
            raise SystemExit("Telegram BOT_TOKEN ni qabul qilmadi. BotFather bergan tokenni tekshiring.") from None
        except TelegramRetryAfter as error:
            logger.warning("Telegram API %s soniya kutishni so‘radi.", error.retry_after)
            await asyncio.sleep(error.retry_after)
        except (TelegramNetworkError, TelegramServerError, TimeoutError):
            logger.warning("api.telegram.org:443 bilan aloqa o‘rnatilmadi. %s soniyadan so‘ng qayta uriniladi.", delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        config = load_config()
    except ValueError as error:
        raise SystemExit(str(error)) from error

    db = Database(config.db_path)
    await db.initialize()

    async with Bot(config.bot_token) as bot:
        services = TaxiServices(bot, db, config)
        dispatcher = create_dispatcher(config, db, services)
        await connect_to_telegram(bot)
        recovery = asyncio.create_task(services.run_recovery(), name="telegram-delivery-recovery")
        try:
            await dispatcher.start_polling(
                bot,
                allowed_updates=dispatcher.resolve_used_update_types(),
                tasks_concurrency_limit=128,
                close_bot_session=False,
            )
        finally:
            recovery.cancel()
            with suppress(asyncio.CancelledError):
                await recovery


if __name__ == "__main__":
    asyncio.run(main())
