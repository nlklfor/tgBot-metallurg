"""
Bot entry point.
"""

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo

from bot.constants import COMMANDS
from bot.handlers import alerts, contact, faq, operator, start, status, widget
from bot.services.drops import start_drop_loop
from bot.services.notify import start_notify_loop
from bot.services.offers import start_offer_loop
from bot.services.order_updates import start_order_updates_loop
from config import SITE_URL, TOKEN
from database.connection import close_pool, db, init_pool

logging.basicConfig(level=logging.INFO, stream=sys.stdout)
logger = logging.getLogger(__name__)

bot = Bot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


async def test_db():
    try:
        await init_pool()
        async with db() as conn:
            await conn.fetchval("SELECT 1")
        print("✅ Database connected successfully")
    except Exception as e:
        print(f"Database connection failed: {e}")
        raise


async def main():
    await test_db()
    await bot.delete_webhook(drop_pending_updates=True)
    await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in COMMANDS])
    # Telegram Mini App: the button next to the message field opens the site
    # inside Telegram. Commands are still there when you type "/".
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="OPEN_ARCHIVE", web_app=WebAppInfo(url=f"{SITE_URL}/"))
        )
    except Exception:
        logging.exception("Could not set the OPEN_ARCHIVE menu button")

    # Order matters: status goes last because its "waiting for a code" handler
    # accepts any text.
    dp.include_router(start.router)
    dp.include_router(operator.router)
    dp.include_router(widget.router)
    dp.include_router(alerts.router)
    dp.include_router(faq.router)
    dp.include_router(contact.router)
    dp.include_router(status.router)

    print("🚀 Bot is starting...")
    tasks = [
        asyncio.create_task(start_notify_loop(bot)),
        asyncio.create_task(start_order_updates_loop(bot)),
        asyncio.create_task(start_drop_loop(bot)),
        asyncio.create_task(start_offer_loop(bot)),
    ]
    try:
        await dp.start_polling(bot)
    finally:
        for t in tasks:
            t.cancel()
        await close_pool()


if __name__ == "__main__":
    asyncio.run(main())
