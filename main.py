import asyncio
import logging
import os

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeChat, BufferedInputFile
from aiohttp import web

from bot import backup, config, db, handlers_admin, handlers_admin2, handlers_user, report
from bot.manager import Manager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")

USER_CMDS = [
    BotCommand(command="start", description="Start"),
    BotCommand(command="new", description="Naya temp mail"),
    BotCommand(command="mymails", description="Active mails"),
    BotCommand(command="inbox", description="Last messages"),
    BotCommand(command="refresh", description="Inbox check"),
    BotCommand(command="delete", description="Mails delete"),
    BotCommand(command="profile", description="Meri profile & stats"),
    BotCommand(command="limits", description="Aaj ka usage"),
    BotCommand(command="custom", description="Custom mail name"),
    BotCommand(command="extend", description="Mail ka time badhao"),
    BotCommand(command="invite", description="Invite & limit badhao"),
    BotCommand(command="top", description="Top inviters"),
    BotCommand(command="support", description="Support se baat karo"),
    BotCommand(command="providers", description="Mail services"),
    BotCommand(command="help", description="Help"),
]


async def health(_):
    return web.Response(text="ok")


async def self_ping(http):
    """Keeps Render's free web service awake (it sleeps after 15 min without HTTP traffic)."""
    if not config.SELF_URL:
        return
    while True:
        await asyncio.sleep(600)
        try:
            async with http.get(f"{config.SELF_URL}/health", timeout=aiohttp.ClientTimeout(total=20)):
                pass
        except Exception as e:
            log.warning("self ping failed: %s", e)


async def auto_backup(bot):
    """Daily DB backup sent to the first admin (set AUTO_BACKUP=0 to disable)."""
    if os.getenv("AUTO_BACKUP", "1") != "1" or not config.ADMIN_IDS:
        return
    await asyncio.sleep(600)
    while True:
        try:
            raw = await backup.make()
            await bot.send_document(min(config.ADMIN_IDS), BufferedInputFile(raw, filename=f"auto_backup_{db.today()}.json"),
                                    caption="💾 Daily auto-backup. Restore: file pe reply karke /restore")
        except Exception as e:
            log.warning("auto backup failed: %s", e)
        await asyncio.sleep(86400)


async def main():
    if not config.BOT_TOKEN or not config.MONGO_URI:
        raise SystemExit("BOT_TOKEN aur MONGO_URI environment variables zaroori hain.")
    await db.init()

    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    http = aiohttp.ClientSession(headers={"User-Agent": "Mozilla/5.0 (compatible; TempMailBot/1.0)"})
    manager = Manager(bot, http)

    dp = Dispatcher(storage=MemoryStorage())
    dp["manager"] = manager
    # Dispatcher level pe, taaki teeno routers ko cleared state dikhe
    dp.message.outer_middleware(handlers_admin.DropState())
    dp.callback_query.outer_middleware(handlers_admin.DropState())
    dp.include_router(handlers_admin.router)
    dp.include_router(handlers_admin2.router)
    dp.include_router(handlers_user.router)

    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()
    log.info("health server on :%s", config.PORT)

    await bot.delete_webhook(drop_pending_updates=False)  # restart ke time aayi join requests na khoye
    await bot.set_my_commands(USER_CMDS)
    for aid in config.ADMIN_IDS:  # /admin visible only to admins
        try:
            await bot.set_my_commands(USER_CMDS + [BotCommand(command="admin", description="Admin panel")],
                                      scope=BotCommandScopeChat(chat_id=aid))
        except Exception:
            pass

    tasks = [asyncio.create_task(manager.run()), asyncio.create_task(self_ping(http)),
             asyncio.create_task(auto_backup(bot))]
    if os.getenv("AUTO_REPORT", "1") == "1":
        tasks.append(asyncio.create_task(report.run(bot, manager)))
    try:
        await dp.start_polling(bot, allowed_updates=["message", "callback_query", "chat_join_request"])
    finally:
        for t in tasks:
            t.cancel()
        await http.close()
        await bot.session.close()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
