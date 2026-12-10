import asyncio
import logging
from collections import defaultdict

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (CallbackQuery, ChatJoinRequest, KeyboardButton, Message,
                           ReplyKeyboardMarkup)

from . import config, db, forcesub, providers
from .manager import Manager
from .utils import esc

log = logging.getLogger(__name__)
router = Router()
NEW_BTN = "📧 New Mail"
KB = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=NEW_BTN)]], resize_keyboard=True, is_persistent=True)
_locks = defaultdict(asyncio.Lock)


class Gate(BaseMiddleware):
    """Ban check + multi force-subscribe for every user interaction."""

    async def __call__(self, handler, event, data):
        user = event.from_user
        if isinstance(event, Message) and event.chat.type != "private":
            return
        if user is None or user.id in config.ADMIN_IDS:
            return await handler(event, data)
        await db.upsert_user(user)
        reply = event.answer if isinstance(event, Message) else event.message.answer
        if await db.is_banned(user.id):
            await reply("🚫 Tum is bot se ban ho.")
            if isinstance(event, CallbackQuery):
                await event.answer()
            return
        if isinstance(event, CallbackQuery) and event.data == "fs:verify":
            return await handler(event, data)
        miss = await forcesub.missing(data["bot"], user.id)
        if miss:
            await reply(forcesub.PROMPT, reply_markup=forcesub.keyboard(miss))
            if isinstance(event, CallbackQuery):
                await event.answer()
            return
        return await handler(event, data)


router.message.outer_middleware(Gate())
router.callback_query.outer_middleware(Gate())


# ---- join requests: just remember them, NEVER approve/decline ----
@router.chat_join_request()
async def on_join_request(req: ChatJoinRequest):
    await db.add_join_request(req.from_user.id, req.chat.id)


@router.callback_query(F.data == "fs:verify")
async def verify(cb: CallbackQuery):
    forcesub._ok.pop(cb.from_user.id, None)
    miss = await forcesub.missing(cb.bot, cb.from_user.id)
    if miss:
        await cb.answer("❌ Abhi sab channels join/request nahi kiye.", show_alert=True)
        return
    await cb.answer("✅ Verified!")
    try:
        await cb.message.delete()
    except Exception:
        pass
    await cb.message.answer("✅ Verification complete! Ab <b>📧 New Mail</b> dabao.", reply_markup=KB)


WELCOME = (
    "👋 <b>Temp Mail Bot</b>\n\n"
    "Neeche <b>📧 New Mail</b> dabao, turant ek temporary email mil jayega. "
    "Mail aate hi yahin auto-forward hogi (OTP bhi detect hota hai).\n\n"
    "📌 Daily limit: <b>{gen}</b> mails create, <b>{recv}</b> messages receive.\n"
    "Saare commands: /help"
)


@router.message(CommandStart())
async def start(m: Message):
    await m.answer(WELCOME.format(gen=db.S()["daily_gen"], recv=db.S()["daily_recv"]), reply_markup=KB)


@router.message(Command("help"))
async def help_(m: Message):
    await m.answer(
        "<b>📖 Commands</b>\n"
        "/new – naya temp mail (ya button dabao)\n"
        "/mymails – active mails list\n"
        "/inbox – last 5 received messages\n"
        "/refresh – inbox abhi check karo\n"
        "/delete – apne saare active mails delete\n"
        "/limits – aaj ka usage\n"
        "/providers – available mail services\n"
        "/help – ye message", reply_markup=KB)


@router.message(Command("new"))
@router.message(F.text == NEW_BTN)
async def new_mail(m: Message, manager: Manager):
    uid = m.from_user.id
    async with _locks[uid]:  # stops double-click spam
        is_admin = db.is_unlimited(uid)
        limit = db.S()["daily_gen"]
        used = await db.used(uid, "gen")
        if not is_admin and used >= limit:
            await m.answer(f"🚫 Aaj ki limit khatam ({used}/{limit}). Kal 12:00 AM (IST) ko reset hogi.")
            return
        wait = await m.answer("⏳ Mail ban raha hai…")
        mb = await manager.create_mailbox(uid)
        if not mb:
            await wait.edit_text("⚠️ Abhi koi provider available nahi hai. Thodi der baad try karo. (Limit cut nahi hui)")
            return
        await db.bump(uid, "gen")
        p = providers.BY_NAME[mb["provider"]]
        warn = "\n⚠️ <i>Public inbox: is address ko jaanne wala koi bhi padh sakta hai. Sensitive kaam ke liye mat use karo.</i>" if p.public else ""
        left = "∞" if is_admin else f"{used + 1}/{limit}"
        await wait.edit_text(
            f"✅ <b>New Mail Ready</b>\n\n📧 <code>{esc(mb['address'])}</code>\n"
            f"🌐 Provider: {p.label}\n⏳ Valid: ~{config.MAIL_TTL_MIN} min\n📊 Aaj bane: {left}\n\n"
            f"Mail aate hi yahan aa jayegi 📩{warn}")


@router.message(Command("mymails"))
async def mymails(m: Message):
    boxes = await db.user_active(m.from_user.id)
    if not boxes:
        await m.answer("Koi active mail nahi. <b>📧 New Mail</b> dabao.")
        return
    lines = []
    for b in boxes:
        mins = max(0, int((b["expires_at"] - db.utcnow()).total_seconds() // 60))
        lines.append(f"• <code>{esc(b['address'])}</code> – {mins} min left")
    await m.answer("<b>📬 Active mails</b>\n" + "\n".join(lines))


@router.message(Command("inbox"))
async def inbox(m: Message):
    msgs = await db.recent_messages(m.from_user.id, 5)
    if not msgs:
        await m.answer("📭 Inbox khali hai.")
        return
    out = []
    for x in msgs:
        body = esc(x["body"][:300]) + ("…" if len(x["body"]) > 300 else "")
        out.append(f"📬 <code>{esc(x['address'])}</code>\n👤 {esc(x['sender'])}\n📝 <b>{esc(x['subject'])}</b>\n{body}")
    await m.answer("\n\n➖➖➖\n\n".join(out), disable_web_page_preview=True)


@router.message(Command("refresh"))
async def refresh(m: Message, manager: Manager):
    boxes = await db.user_active(m.from_user.id)
    if not boxes:
        await m.answer("Koi active mail nahi.")
        return
    done = 0
    for b in boxes:
        done += 1 if await manager.force_poll(b) else 0
    await m.answer("🔄 Check ho gaya." if done else f"⏱ Itni jaldi nahi, {config.MIN_POLL_SECONDS}s ruko. Mail auto aa jayegi.")


@router.message(Command("delete"))
async def delete(m: Message):
    n = await db.deactivate_user(m.from_user.id)
    await m.answer(f"🗑 {n} mail delete kiye." if n else "Koi active mail nahi.")


@router.message(Command("limits"))
async def limits(m: Message):
    g, r = await db.used(m.from_user.id, "gen"), await db.used(m.from_user.id, "recv")
    s = db.S()
    inf = db.is_unlimited(m.from_user.id)
    gl, rl = ("∞", "∞") if inf else (s["daily_gen"], s["daily_recv"])
    await m.answer(f"📊 <b>Aaj ka usage</b>\n📧 Mails created: {g}/{gl}\n📩 Messages received: {r}/{rl}\n"
                   "🔄 Reset: 12:00 AM IST")


@router.message(Command("providers"))
async def plist(m: Message, manager: Manager):
    rows = []
    for p in providers.ALL:
        if p.available() and p.name not in db.S()["disabled"]:
            rows.append(f"{'🟡' if manager.cooling(p) else '🟢'} {p.label}{' (public)' if p.public else ''}")
    await m.answer("<b>🌐 Mail services (auto-rotation)</b>\n" + "\n".join(rows))


@router.message(F.text & ~F.text.startswith("/"))
async def fallback(m: Message):
    await m.answer("Neeche <b>📧 New Mail</b> button dabao ya /help dekho.", reply_markup=KB)
