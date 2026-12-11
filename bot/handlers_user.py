import asyncio
import logging
import re
import time
from collections import defaultdict
from urllib.parse import quote

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, ChatJoinRequest, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, Message, ReplyKeyboardMarkup)

from . import config, db, forcesub, providers
from .manager import Manager, copy_button
from .providers.base import NameTaken
from .utils import esc, ist

log = logging.getLogger(__name__)
router = Router()
NEW_BTN = "📧 New Mail"
KB = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=NEW_BTN)]], resize_keyboard=True, is_persistent=True)
_locks = defaultdict(asyncio.Lock)
_last_support = {}


class Sup(StatesGroup):
    waiting = State()


class Gate(BaseMiddleware):
    """Ban check + multi force-subscribe + referral credit for every user interaction."""

    async def __call__(self, handler, event, data):
        user = event.from_user
        if isinstance(event, Message) and event.chat.type != "private":
            return
        if user is None or user.id in config.ADMIN_IDS:
            return await handler(event, data)

        ref = None  # /start ref_<id>
        if isinstance(event, Message) and event.text and event.text.startswith("/start "):
            p = event.text.split(maxsplit=1)[1].strip()
            if p.startswith("ref_") and p[4:].isdigit():
                ref = int(p[4:])
                if ref == user.id or not await db.user_exists(ref):
                    ref = None
        await db.upsert_user(user, ref)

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
        await credit(data["bot"], user.id)
        return await handler(event, data)


async def credit(bot, uid):
    """Invited user is verified -> reward the inviter (once)."""
    res = await db.credit_referral(uid)
    if res:
        rid, until = res
        try:
            await bot.send_message(
                rid, f"🎉 Tumhare invite se ek naya user join hua!\n"
                     f"🚀 {config.BOOST_GEN} mails/day unlock hue.\n⏳ Active till: {ist(until)}")
        except Exception:
            pass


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
    await credit(cb.bot, cb.from_user.id)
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
    "🎁 Dosto ko /invite karo aur limit badhao!\n"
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
        "/profile – tumhari profile aur stats\n"
        "/limits – aaj ka usage\n"
        "/custom – apni pasand ka naam (invite boost wale)\n"
        "/extend – mail ka time badhao\n"
        "/invite – dosto ko invite karo, limit badhao\n"
        "/top – top inviters leaderboard\n"
        "/support – support se contact karo\n"
        "/providers – available mail services\n"
        "/help – ye message", reply_markup=KB)


async def make_mail(m: Message, manager: Manager, name=None):
    uid = m.from_user.id
    async with _locks[uid]:  # stops double-click spam
        gl, _ = await db.limits_for(uid)
        used = await db.used(uid, "gen")
        if gl is not None and used >= gl:
            await m.answer(f"🚫 Aaj ki limit khatam ({used}/{gl}). Kal 12:00 AM (IST) ko reset hogi.\n"
                           f"🎁 Abhi limit badhane ke liye /invite use karo.")
            return
        wait = await m.answer("⏳ Mail ban raha hai…")
        try:
            mb = await manager.create_mailbox(uid, name)
        except NameTaken:
            await wait.edit_text("❌ Ye naam pehle se liya ja chuka hai, koi dusra naam try karo. (Limit cut nahi hui)")
            return
        if not mb:
            await wait.edit_text("⚠️ Abhi koi provider available nahi hai. Thodi der baad try karo. (Limit cut nahi hui)")
            return
        await db.bump(uid, "gen")
        p = providers.BY_NAME[mb["provider"]]
        warn = "\n⚠️ <i>Public inbox: is address ko jaanne wala koi bhi padh sakta hai. Sensitive kaam ke liye mat use karo.</i>" if p.public else ""
        left = "∞" if gl is None else f"{used + 1}/{gl}"
        btn = copy_button(mb["address"], "📋 Copy address")
        await wait.edit_text(
            f"✅ <b>New Mail Ready</b>\n\n📧 <code>{esc(mb['address'])}</code>\n"
            f"🌐 Provider: {p.label}\n⏳ Valid: ~{config.MAIL_TTL_MIN} min (/extend se badhao)\n📊 Aaj bane: {left}\n\n"
            f"Mail aate hi yahan aa jayegi 📩{warn}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[btn]]) if btn else None)


@router.message(Command("new"))
@router.message(F.text == NEW_BTN)
async def new_mail(m: Message, manager: Manager):
    await make_mail(m, manager)


@router.message(Command("custom"))
async def custom(m: Message, command: CommandObject, manager: Manager):
    gl, _ = await db.limits_for(m.from_user.id)
    if not (gl is None or await db.boost_until(m.from_user.id)):
        await m.answer("🔒 Custom name sirf <b>invite boost</b> active hone par milta hai.\n🎁 /invite karo aur unlock karo!")
        return
    name = (command.args or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{3,19}", name):
        await m.answer("Use: <code>/custom myname</code>\n4-20 characters: a-z, 0-9, . _ -")
        return
    await make_mail(m, manager, name)


@router.message(Command("extend"))
async def extend(m: Message):
    n = await db.extend_user(m.from_user.id)
    await m.answer(f"⏳ {n} mail ka time +{config.MAIL_TTL_MIN} min badh gaya. (Ek mail ke liye max 3 baar)" if n
                   else "Koi mail extend nahi hua (active mail nahi hai ya 3 baar extend ho chuka).")


@router.message(Command("top"))
async def top(m: Message):
    rows = await db.top_referrers(10)
    if not rows:
        await m.answer("Abhi leaderboard khali hai. /invite karke pehle bano! 🏆")
        return
    medals = ["🥇", "🥈", "🥉"] + ["🔹"] * 7
    lines = [f"{medals[i]} {esc((r.get('name') or 'User').split()[0][:10])} — <b>{r['ref_count']}</b> invites"
             for i, r in enumerate(rows)]
    await m.answer("🏆 <b>Top Inviters</b>\n\n" + "\n".join(lines))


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
    uid = m.from_user.id
    g, r = await db.used(uid, "gen"), await db.used(uid, "recv")
    gl, rl = await db.limits_for(uid)
    bu = await db.boost_until(uid)
    boost = f"\n🚀 Invite boost active till: {ist(bu)}" if bu and gl is not None else ""
    await m.answer(f"📊 <b>Aaj ka usage</b>\n📧 Mails created: {g}/{gl if gl is not None else '∞'}\n"
                   f"📩 Messages received: {r}/{rl if rl is not None else '∞'}{boost}\n🔄 Reset: 12:00 AM IST")


@router.message(Command("profile"))
async def profile(m: Message):
    u = m.from_user
    uid = u.id
    doc = await db.get_user(uid) or {}
    gl, rl = await db.limits_for(uid)
    g, r = await db.used(uid, "gen"), await db.used(uid, "recv")
    active = len(await db.user_active(uid))
    bu = await db.boost_until(uid)
    lim = lambda x: "∞" if x is None else x
    custom_ok = gl is None or bool(bu)
    text = (
        "👤 <b>Profile</b>\n\n"
        f"🆔 ID: <code>{uid}</code>\n"
        f"📛 Name: {esc(u.full_name)}\n\n"
        f"📬 Active addresses: <b>{active}/{lim(gl)}</b>\n"
        f"🆕 New addresses today: <b>{g}/{lim(gl)}</b>\n"
        f"✏️ Custom name: <b>{'available (/custom name)' if custom_ok else 'not available (invite se unlock)'}</b>\n"
        f"📩 Mails today: <b>{r}/{lim(rl)}</b>\n"
        f"👥 Referrals: <b>{doc.get('ref_count', 0)}</b>"
    )
    if bu and gl is not None:
        text += f"\n\n🚀 Invite boost active till: {ist(bu)}"
    await m.answer(text + "\n\n🎁 Limit badhane ke liye /invite")


@router.message(Command("invite"))
async def invite(m: Message):
    uid = m.from_user.id
    me = await m.bot.me()
    link = f"https://t.me/{me.username}?start=ref_{uid}"
    u = await db.get_user(uid) or {}
    bu = await db.boost_until(uid)
    status = f"\n🚀 Boost active till: <b>{ist(bu)}</b>" if bu else ""
    share = "https://t.me/share/url?url=" + quote(link) + "&text=" + quote("Free temp mail bot 📧 – OTP aur signup ke liye")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📤 Share link", url=share)]])
    await m.answer(
        f"🎁 <b>Invite & Earn</b>\n\n"
        f"Har naye user ke liye jo tumhare link se join karke verify kare, tumhe milenge "
        f"<b>{config.BOOST_DAYS} din</b> tak <b>{config.BOOST_GEN} mails/day</b> (normal: {db.S()['daily_gen']}).\n"
        f"Boost days ek ke upar ek jud jate hain.\n\n"
        f"🔗 Tumhara link:\n<code>{link}</code>\n\n"
        f"👥 Successful invites: <b>{u.get('ref_count', 0)}</b>{status}",
        reply_markup=kb, disable_web_page_preview=True)


# ---------------- support ----------------
@router.message(Command("support"))
async def support(m: Message, state: FSMContext):
    await state.set_state(Sup.waiting)
    await m.answer("🆘 <b>Support</b>\nApni problem likh ke bhejo (text ya screenshot). Cancel: /cancel")


@router.message(Command("cancel"))
async def ucancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Cancelled.", reply_markup=KB)


@router.message(Sup.waiting)
async def support_send(m: Message, state: FSMContext):
    uid = m.from_user.id
    if time.time() - _last_support.get(uid, 0) < 30:
        await m.answer("⏱ Thoda ruko, 30 sec baad dobara bhejo.")
        return
    await state.clear()
    _last_support[uid] = time.time()
    await db.add_support(uid, m.text or m.caption or "[media]")
    head = (f"📩 <b>Support message</b>\n👤 {esc(m.from_user.full_name)} (@{esc(m.from_user.username or '-')})\n"
            f"🆔 <code>{uid}</code>\n↩️ <code>/reply {uid} your message</code>")
    sent = 0
    for aid in config.ADMIN_IDS:
        try:
            await m.bot.send_message(aid, head)
            await m.copy_to(aid)
            sent += 1
        except Exception:
            pass
    await m.answer("✅ Support ko message bhej diya. Jawab isi bot me aayega." if sent
                   else "⚠️ Abhi support available nahi hai, baad me try karo.", reply_markup=KB)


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
