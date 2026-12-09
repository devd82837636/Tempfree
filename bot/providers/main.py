import asyncio
import logging

import aiohttp
from aiohttp import web
from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, BotCommandScopeChat, CallbackQuery, Message

from . import config, ctx, db, forcesub
from .handlers import admin, user
from .manager import Manager

log = logging.getLogger("main")


class Guard(BaseMiddleware):
    """Ban check + force-subscribe gate for every user message / button."""

    async def __call__(self, handler, event, data):
        u = data.get("event_from_user")
        if not u or u.is_bot:
            return await handler(event, data)
        msg = event if isinstance(event, Message) else event.message
        if isinstance(event, Message) and event.chat.type != "private":
            return
        await db.ensure_user(u)
        if u.id in config.ADMIN_IDS:
            return await handler(event, data)
        if u.id in db.BANNED:
            if isinstance(event, Message):
                await event.answer("🚫 You are banned.")
            return
        if isinstance(event, CallbackQuery) and event.data == "fs:verify":
            return await handler(event, data)
        left = await forcesub.missing(event.bot, u.id)
        if left:
            await msg.answer(forcesub.GATE_TEXT, reply_markup=forcesub.gate_kb(left))
            if isinstance(event, CallbackQuery):
                await event.answer()
            return
        return await handler(event, data)


async def web_app(session):
    app = web.Application()

    async def ok(_):
        return web.Response(text="ok")

    app.router.add_get("/", ok)
    app.router.add_get("/health", ok)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()


async def self_ping(session):
    if not config.SELF_URL:
        return
    while True:
        await asyncio.sleep(600)
        try:
            async with session.get(config.SELF_URL + "/health", timeout=aiohttp.ClientTimeout(total=15)):
                pass
        except Exception:  # noqa
            pass


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not config.BOT_TOKEN or not config.MONGO_URI:
        raise SystemExit("BOT_TOKEN and MONGO_URI are required")
    await db.init()
    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    session = aiohttp.ClientSession()
    await web_app(session)

    mg = Manager(bot, session)
    mg.on_mail, mg.on_notice = user.deliver, user.notice
    ctx.manager = mg
    await mg.start()

    dp = Dispatcher(storage=MemoryStorage())
    dp.message.outer_middleware(Guard())
    dp.callback_query.outer_middleware(Guard())
    dp.include_routers(admin.router, forcesub.router, user.router)

    cmds = [BotCommand(command=c, description=d) for c, d in user.COMMANDS]
    await bot.set_my_commands(cmds)
    for aid in config.ADMIN_IDS:  # /admin is visible only to admins
        try:
            await bot.set_my_commands(cmds + [BotCommand(command="admin", description="🛠 Admin panel")],
                                      scope=BotCommandScopeChat(chat_id=aid))
        except Exception:  # noqa
            pass

    await bot.delete_webhook(drop_pending_updates=True)
    asyncio.create_task(self_ping(session))
    log.info("Bot started")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await session.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
