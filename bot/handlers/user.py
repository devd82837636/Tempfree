import html
import logging
from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup

from .. import config, ctx, db
from ..utils import extract_otps, html_to_text, pick_links, short

log = logging.getLogger("user")
router = Router()
e = html.escape
BTN = "📧 New Mail"
KB = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BTN)]], resize_keyboard=True,
                         is_persistent=True, input_field_placeholder="Tap 📧 New Mail")
creating = set()

COMMANDS = [
    ("start", "🚀 Start the bot"), ("new", "📧 Generate new temp mail"), ("mail", "📬 Show current mail"),
    ("inbox", "📥 Recent messages"), ("read", "📖 Read a message: /read 1"), ("delete", "🗑 Delete current mail"),
    ("history", "🕘 Your last addresses"), ("limit", "📊 Today's usage"), ("providers", "🌐 Provider status"),
    ("help", "❓ How it works"), ("about", "ℹ️ About"), ("ping", "🏓 Check bot"),
]


def reset_in():
    n = datetime.now(config.IST)
    nxt = (n + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    s = int((nxt - n).total_seconds())
    return f"{s // 3600}h {s % 3600 // 60}m"


async def welcome(m: Message, user):
    await m.answer(
        f"👋 <b>Welcome {e(user.first_name or 'there')}!</b>\n\n"
        "Get a free disposable email in one tap — OTPs and verification mails arrive here automatically.\n\n"
        f"📊 Free limits: <b>{db.limit_mail()}</b> mails/day · <b>{db.limit_recv()}</b> received messages/day\n"
        f"⏱ Each mailbox lives {db.ttl_min()} min.\n\nTap <b>{BTN}</b> 👇", reply_markup=KB)


@router.message(CommandStart())
async def start(m: Message):
    await welcome(m, m.from_user)


@router.message(Command("help"))
async def help_(m: Message):
    await m.answer(
        "❓ <b>How it works</b>\n1️⃣ Tap <b>📧 New Mail</b>\n2️⃣ Use the address on any site\n"
        "3️⃣ Mails (with OTP / links) arrive here automatically\n\n"
        "<b>Commands</b>\n" + "\n".join(f"/{c} — {d}" for c, d in COMMANDS) +
        "\n\n⚠️ Don't use temp mail for banking or important accounts.", reply_markup=KB)


@router.message(Command("about"))
async def about(m: Message):
    await m.answer("ℹ️ Free temp-mail bot. Rotates between many free providers automatically.\n"
                   "Mails are deleted after 24h. No ads, no payments.")


@router.message(Command("ping"))
async def ping(m: Message):
    await m.answer("🏓 Alive")


@router.message(Command("new"))
@router.message(F.text == BTN)
async def new_mail(m: Message):
    uid = m.from_user.id
    if uid in creating:
        return await m.answer("⏳ Already creating, wait a moment…")
    creating.add(uid)
    try:
        admin = uid in config.ADMIN_IDS
        if not admin and not await db.reserve_gen(uid, db.limit_mail()):
            return await m.answer(f"🚫 <b>Daily limit reached</b> ({db.limit_mail()}/{db.limit_mail()} mails).\n"
                                  f"Resets at 12:00 AM IST (in {reset_in()}).", reply_markup=KB)
        wait = await m.answer("⏳ Creating your mailbox…")
        try:
            box = await ctx.manager.create_mailbox(uid)
        except Exception:  # noqa
            if not admin:
                await db.refund_gen(uid)
            return await wait.edit_text("⚠️ All mail servers are busy right now. Try again in a minute.\n(Your daily quota was not used.)")
        u = await db.usage(uid)
        p = ctx.manager.providers[box["provider"]]
        await wait.edit_text(
            f"✅ <b>Your temp mail</b>\n\n<code>{e(box['address'])}</code>\n\n"
            f"🌐 {p.label}{' · ⚠️ public inbox' if p.public else ''}\n"
            f"⏱ Valid {db.ttl_min()} min · 📥 mails arrive here automatically\n"
            f"📊 Today: {u['gen']}/{db.limit_mail()} mails · {u['recv']}/{db.limit_recv()} messages")
    finally:
        creating.discard(uid)


@router.message(Command("mail"))
async def mail(m: Message):
    b = await db.active_box(m.from_user.id)
    if not b or b["expires"] <= db.now():
        return await m.answer("📭 No active mailbox. Tap <b>📧 New Mail</b>.", reply_markup=KB)
    left = int((b["expires"] - db.now()).total_seconds() // 60)
    await m.answer(f"📬 <code>{e(b['address'])}</code>\n⏱ {left} min left")


@router.message(Command("inbox"))
async def inbox(m: Message):
    uid = m.from_user.id
    await db.nudge(uid, config.MIN_POLL_SECONDS)
    msgs = await db.list_msgs(uid, 10)
    if not msgs:
        return await m.answer("📭 Inbox empty. New mails are delivered automatically.")
    lines = []
    for i, x in enumerate(msgs, 1):
        t = x["created"].astimezone(config.IST).strftime("%H:%M")
        lines.append(f"{i}. <b>{e(short(x['subject'] or '(no subject)', 40))}</b> — {e(short(x['sender'], 30))} · {t}")
    await m.answer("📥 <b>Last messages</b>\n" + "\n".join(lines) + "\n\nRead one: /read 1")


@router.message(Command("read"))
async def read(m: Message):
    parts = (m.text or "").split()
    n = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
    msgs = await db.list_msgs(m.from_user.id, 10)
    if not msgs or n < 1 or n > len(msgs):
        return await m.answer("❌ No such message. See /inbox")
    await m.answer(fmt_mail(msgs[n - 1]), disable_web_page_preview=True)


@router.message(Command("delete"))
async def delete(m: Message):
    olds = await db.deactivate_user_boxes(m.from_user.id)
    await m.answer("🗑 Mailbox deleted." if olds else "📭 Nothing to delete.", reply_markup=KB)


@router.message(Command("history"))
async def history(m: Message):
    hs = await db.history(m.from_user.id, 10)
    if not hs:
        return await m.answer("🕘 No history yet.")
    await m.answer("🕘 <b>Your last addresses</b>\n" + "\n".join(
        f"• <code>{e(h['address'])}</code> {'🟢' if h['active'] else '⚪'}" for h in hs))


@router.message(Command("limit"))
async def limit(m: Message):
    u = await db.usage(m.from_user.id)
    await m.answer(f"📊 <b>Today</b>\n📧 Mails: {u['gen']}/{db.limit_mail()}\n"
                   f"📥 Messages: {u['recv']}/{db.limit_recv()}\n🔄 Resets in {reset_in()} (12:00 AM IST)")


@router.message(Command("providers"))
async def providers(m: Message):
    icon = {"ok": "✅", "cooldown": "⏳", "off": "🔧", "nokey": "🔑"}
    mg = ctx.manager
    lines = [f"{icon[mg.status(n)]} {p.label}" for n, p in mg.providers.items() if mg.status(n) != "nokey"]
    await m.answer("🌐 <b>Providers</b> (auto-rotated)\n" + "\n".join(lines) + "\n\n⏳ = cooling down, 🔧 = maintenance")


# ---------- delivery (called by manager) ----------
def fmt_mail(x) -> str:
    out = [f"📩 <b>New mail</b>\n<b>To:</b> <code>{e(x['address'])}</code>\n"
           f"<b>From:</b> {e(short(x['sender'], 100))}\n<b>Subject:</b> {e(short(x['subject'], 150) or '(no subject)')}"]
    if x.get("otps"):
        out.append("🔑 <b>OTP:</b> " + "  ".join(f"<code>{o}</code>" for o in x["otps"]))
    if x.get("body"):
        out.append(e(short(x["body"], 2500)))
    for l in x.get("links", []):
        out.append(f'🔗 <a href="{e(l, quote=True)}">Open verification link</a>')
    return "\n\n".join(out)


async def deliver(uid, box, msg):
    text, links = (msg.text or "").strip(), []
    if msg.html:
        t2, links = html_to_text(msg.html)
        text = text or t2
    allt = f"{msg.subject}\n{text}"
    doc = {"user_id": uid, "address": box["address"], "sender": msg.sender, "subject": msg.subject,
           "body": short(text, 3000), "otps": extract_otps(allt), "links": pick_links(text, links),
           "created": db.now()}
    await db.save_msg(doc)
    await ctx.manager.bot.send_message(uid, fmt_mail(doc), disable_web_page_preview=True)


async def notice(uid, text):
    try:
        await ctx.manager.bot.send_message(uid, text)
    except Exception:  # noqa
        pass
