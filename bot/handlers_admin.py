import asyncio
import logging

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command, Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from . import config, db, forcesub, providers
from .manager import Manager
from .utils import esc

log = logging.getLogger(__name__)
router = Router()


class IsAdmin(Filter):
    async def __call__(self, event) -> bool:
        u = getattr(event, "from_user", None)
        return bool(u and u.id in config.ADMIN_IDS)


router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


class DropState(BaseMiddleware):
    """Admin koi command / New Mail / panel button dabaye to purana pending input cancel.
    Warna /userinfo ya /reply jaisi command broadcast me chali jati thi."""

    async def __call__(self, handler, event, data):
        user, state = event.from_user, data.get("state")
        if state and user and user.id in config.ADMIN_IDS:
            if isinstance(event, Message):
                text = event.text or ""
                leave = text.startswith("/") or text == "📧 New Mail"
            else:  # adm:cm: ko pichle step ka data chahiye
                cd = event.data or ""
                leave = cd.startswith("adm:") and not cd.startswith("adm:cm:")
            if leave:
                await state.set_state(None)
                data["raw_state"] = None
        return await handler(event, data)


class A(StatesGroup):
    broadcast = State()
    ban = State()
    unban = State()
    chan = State()
    gen = State()
    recv = State()
    vip = State()


def panel_kb():
    b = InlineKeyboardBuilder()
    for t, c in [("📊 Stats", "stats"), ("📈 Daily Report", "report"), ("📢 Broadcast", "bc"), ("🚫 Ban", "ban"), ("✅ Unban", "unban"),
                 ("📡 Force-Sub Channels", "chs"), ("🔌 Providers", "prov"), ("⚙️ Limits", "lim"), ("🎁 Full Access", "vip"),
                 ("👤 User Info", "uinfo"), ("💬 Reply to user", "reply"), ("🔑 API Keys", "keys"),
                 ("💾 Backup", "backup"), ("♻️ Restore", "restore")]:
        b.button(text=t, callback_data=f"adm:{c}")
    b.adjust(2)
    return b.as_markup()


def back_kb():
    b = InlineKeyboardBuilder()
    b.button(text="⬅️ Back", callback_data="adm:home")
    return b.as_markup()


PANEL = ("🛠 <b>Admin Panel</b>\nSab admin features yahin hain.\n\n"
         "<b>Typed commands (sirf admin):</b>\n"
         "<code>/userinfo id|@username</code>\n"
         "<code>/broadcast text</code> (ya kisi message pe reply karke /broadcast)\n"
         "<code>/reply user_id text</code>\n"
         "<code>/report</code> · <code>/api_keys</code> · <code>/backup</code> · <code>/restore</code> (backup file pe reply)")


@router.message(Command("cancel"))
async def cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Cancelled.", reply_markup=back_kb())


@router.message(Command("admin"))
async def admin(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(PANEL, reply_markup=panel_kb())


@router.callback_query(F.data == "adm:home")
async def home(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text(PANEL, reply_markup=panel_kb())
    await cb.answer()


# ---------------- stats ----------------
@router.callback_query(F.data == "adm:stats")
async def stats(cb: CallbackQuery):
    total = await db.users.count_documents({})
    banned = await db.users.count_documents({"banned": True})
    today_new = await db.users.count_documents({"gen_day": db.today()})
    active = await db.count_active()
    created = await db.mailboxes.count_documents({})
    chs = len(await db.list_channels())
    boosted = await db.users.count_documents({"boost_until": {"$gt": db.utcnow()}})
    refs = await db.users.count_documents({"ref_credited": True})
    await cb.message.edit_text(
        f"🚀 Boosted users: {boosted} · 🔗 Total referrals: {refs} · 🎁 Full access: {len(db.vip_ids())}\n"
        f"📊 <b>Stats</b>\n👥 Users: {total}\n🚫 Banned: {banned}\n🟢 Aaj mail banane wale: {today_new}\n"
        f"📬 Active mailboxes: {active}\n📧 Total mails created: {created}\n📡 Force-sub channels: {chs}",
        reply_markup=back_kb())
    await cb.answer()


# ---------------- broadcast ----------------
@router.callback_query(F.data == "adm:bc")
async def bc(cb: CallbackQuery, state: FSMContext):
    await state.set_state(A.broadcast)
    await cb.message.edit_text("📢 Broadcast message bhejo (text/photo/kuch bhi). Cancel: /cancel")
    await cb.answer()


@router.message(A.broadcast)
async def bc_send(m: Message, state: FSMContext):
    await state.clear()
    ids = await db.all_user_ids()
    status = await m.answer(f"Sending to {len(ids)} users…")
    ok = fail = 0
    for uid in ids:
        try:
            await m.copy_to(uid)
            ok += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
            try:
                await m.copy_to(uid)
                ok += 1
            except Exception:
                fail += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await status.edit_text(f"✅ Broadcast done\nSent: {ok}\nFailed: {fail}", reply_markup=back_kb())


# ---------------- ban / unban ----------------
@router.callback_query(F.data.in_({"adm:ban", "adm:unban"}))
async def ban_ask(cb: CallbackQuery, state: FSMContext):
    is_ban = cb.data == "adm:ban"
    await state.set_state(A.ban if is_ban else A.unban)
    await cb.message.edit_text(f"{'🚫 Ban' if is_ban else '✅ Unban'} karne ke liye user ID bhejo. Cancel: /cancel")
    await cb.answer()


@router.message(A.ban)
@router.message(A.unban)
async def ban_do(m: Message, state: FSMContext):
    flag = await state.get_state() == A.ban.state
    await state.clear()
    if not (m.text or "").strip().isdigit():
        await m.answer("❌ Valid numeric ID bhejo.", reply_markup=back_kb())
        return
    uid = int(m.text)
    ok = await db.set_ban(uid, flag)
    if ok and flag:
        await db.deactivate_user(uid)  # banned user ke active mails bhi band
    await m.answer(("✅ Done" if ok else "❌ User DB me nahi mila"), reply_markup=back_kb())


# ---------------- force-sub channels ----------------
async def channels_view(cb: CallbackQuery):
    chs = await db.list_channels()
    b = InlineKeyboardBuilder()
    for c in chs:
        b.button(text=f"❌ {c['title']} ({'request' if c['mode']=='request' else 'join'})", callback_data=f"adm:chdel:{c['_id']}")
    b.button(text="➕ Add channel", callback_data="adm:chadd")
    b.button(text="⬅️ Back", callback_data="adm:home")
    b.adjust(1)
    txt = "📡 <b>Force-Sub Channels</b>\nNaam pe tap = remove.\n\n" + (
        "\n".join(f"• {esc(c['title'])} — <code>{c['_id']}</code> — {c['mode']}" for c in chs) or "Koi channel nahi.")
    await cb.message.edit_text(txt, reply_markup=b.as_markup())


@router.callback_query(F.data == "adm:chs")
async def chs(cb: CallbackQuery):
    await channels_view(cb)
    await cb.answer()


@router.callback_query(F.data.startswith("adm:chdel:"))
async def chdel(cb: CallbackQuery):
    await db.del_channel(int(cb.data.split(":")[2]))
    forcesub.clear_cache()
    await channels_view(cb)
    await cb.answer("Removed")


@router.callback_query(F.data == "adm:chadd")
async def chadd(cb: CallbackQuery, state: FSMContext):
    await state.set_state(A.chan)
    await cb.message.edit_text(
        "Channel ka <b>@username</b> ya <b>-100…ID</b> bhejo.\n"
        "⚠️ Pehle bot ko us channel me <b>admin</b> banao (Invite Users permission ke saath). Cancel: /cancel")
    await cb.answer()


@router.message(A.chan)
async def chan_in(m: Message, state: FSMContext):
    txt = (m.text or "").strip()
    try:
        chat = await m.bot.get_chat(int(txt) if txt.lstrip("-").isdigit() else txt)
        me = await m.bot.get_chat_member(chat.id, (await m.bot.me()).id)
        if me.status not in ("administrator", "creator"):
            raise ValueError("Bot is channel ka admin nahi hai")
    except Exception as e:
        await m.answer(f"❌ {esc(str(e))}\nDobara ID bhejo ya /cancel.")
        return
    await state.clear()
    await state.update_data(chat_id=chat.id, title=chat.title or str(chat.id), username=chat.username)
    b = InlineKeyboardBuilder()
    b.button(text="➕ Direct Join", callback_data="adm:cm:join")
    b.button(text="📩 Join Request (approve nahi hoga)", callback_data="adm:cm:request")
    b.adjust(1)
    await m.answer(f"✅ Channel mila: <b>{esc(chat.title)}</b>\nMode chuno:", reply_markup=b.as_markup())


@router.callback_query(F.data.startswith("adm:cm:"))
async def chan_mode(cb: CallbackQuery, state: FSMContext):
    mode = cb.data.split(":")[2]
    d = await state.get_data()
    await state.clear()
    if "chat_id" not in d:
        await cb.answer("Session expire, dobara add karo", show_alert=True)
        return
    try:
        if mode == "request":
            link = (await cb.bot.create_chat_invite_link(d["chat_id"], name="forcesub", creates_join_request=True)).invite_link
        elif d.get("username"):
            link = f"https://t.me/{d['username']}"
        else:
            link = (await cb.bot.create_chat_invite_link(d["chat_id"], name="forcesub")).invite_link
    except Exception as e:
        await cb.message.edit_text(f"❌ Link nahi bana: {esc(str(e))}", reply_markup=back_kb())
        return
    await db.add_channel({"_id": d["chat_id"], "title": d["title"], "mode": mode, "link": link})
    forcesub.clear_cache()
    await cb.message.edit_text(f"✅ Added: <b>{esc(d['title'])}</b> ({mode})", reply_markup=back_kb())
    await cb.answer()


# ---------------- providers ----------------
async def prov_view(cb: CallbackQuery, manager: Manager):
    off = db.S()["disabled"]
    b = InlineKeyboardBuilder()
    lines = []
    for p in providers.ALL:
        st = manager.state[p.name]
        if not p.available():
            icon = "🔑"
        elif p.name in off:
            icon = "⛔"
        elif manager.cooling(p):
            icon = "🟡"
        else:
            icon = "🟢"
        lines.append(f"{icon} {p.label}{' 🧪' if p.experimental else ''}{' 🌍' if p.public else ''} — ok:{st['ok']} fails:{st['fails']}")
        if p.available():
            b.button(text=f"{'Enable' if p.name in off else 'Disable'} {p.label}", callback_data=f"adm:ptog:{p.name}")
    b.button(text="♻️ Reset health", callback_data="adm:preset")
    b.button(text="⬅️ Back", callback_data="adm:home")
    b.adjust(2)
    legend = "\n\n🟢 ok  🟡 paused (10m)  ⛔ admin off  🔑 key missing  🧪 experimental  🌍 public inbox"
    await cb.message.edit_text("🔌 <b>Providers</b>\n" + "\n".join(lines) + legend, reply_markup=b.as_markup())


@router.callback_query(F.data == "adm:prov")
async def prov(cb: CallbackQuery, manager: Manager):
    await prov_view(cb, manager)
    await cb.answer()


@router.callback_query(F.data.startswith("adm:ptog:"))
async def ptog(cb: CallbackQuery, manager: Manager):
    name = cb.data.split(":")[2]
    off = list(db.S()["disabled"])
    off.remove(name) if name in off else off.append(name)
    await db.set_setting("disabled", off)
    await prov_view(cb, manager)
    await cb.answer()


@router.callback_query(F.data == "adm:preset")
async def preset(cb: CallbackQuery, manager: Manager):
    manager.reset_health()
    await prov_view(cb, manager)
    await cb.answer("Reset")


# ---------------- limits ----------------
@router.callback_query(F.data == "adm:lim")
async def lim(cb: CallbackQuery):
    s = db.S()
    b = InlineKeyboardBuilder()
    b.button(text="✏️ Daily mail create limit", callback_data="adm:setgen")
    b.button(text="✏️ Daily receive limit", callback_data="adm:setrecv")
    b.button(text="⬅️ Back", callback_data="adm:home")
    b.adjust(1)
    await cb.message.edit_text(f"⚙️ <b>Limits</b>\n📧 Create/day: {s['daily_gen']}\n📩 Receive/day: {s['daily_recv']}",
                               reply_markup=b.as_markup())
    await cb.answer()


@router.callback_query(F.data.in_({"adm:setgen", "adm:setrecv"}))
async def lim_ask(cb: CallbackQuery, state: FSMContext):
    await state.set_state(A.gen if cb.data == "adm:setgen" else A.recv)
    await cb.message.edit_text("Naya number bhejo (1-1000). Cancel: /cancel")
    await cb.answer()


@router.message(A.gen)
@router.message(A.recv)
async def lim_set(m: Message, state: FSMContext):
    key = "daily_gen" if await state.get_state() == A.gen.state else "daily_recv"
    await state.clear()
    t = (m.text or "").strip()
    if not t.isdigit() or not 1 <= int(t) <= 1000:
        await m.answer("❌ 1 se 1000 ke beech number bhejo.", reply_markup=back_kb())
        return
    await db.set_setting(key, int(t))
    await m.answer(f"✅ {key} = {t}", reply_markup=back_kb())


# ---------------- hidden unlimited access ----------------
async def vip_view(cb: CallbackQuery):
    ids = db.vip_ids()
    b = InlineKeyboardBuilder()
    for i in ids:
        b.button(text=f"❌ {i}", callback_data=f"adm:vipdel:{i}")
    b.button(text="➕ Give access", callback_data="adm:vipadd")
    b.button(text="⬅️ Back", callback_data="adm:home")
    b.adjust(2)
    txt = "🎁 <b>Full Access</b> (unlimited mails + messages)\nID pe tap = access hatao.\n\n" + (
        "\n".join(f"• <code>{i}</code>" for i in ids) or "Abhi kisi ko nahi diya.")
    await cb.message.edit_text(txt, reply_markup=b.as_markup())


@router.callback_query(F.data == "adm:vip")
async def vip(cb: CallbackQuery):
    await vip_view(cb)
    await cb.answer()


@router.callback_query(F.data.startswith("adm:vipdel:"))
async def vip_del(cb: CallbackQuery):
    await db.set_vip(int(cb.data.split(":")[2]), False)
    await vip_view(cb)
    await cb.answer("Removed")


@router.callback_query(F.data == "adm:vipadd")
async def vip_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(A.vip)
    await cb.message.edit_text("Jisko unlimited access dena hai uski numeric user ID bhejo. Cancel: /cancel")
    await cb.answer()


@router.message(A.vip)
async def vip_set(m: Message, state: FSMContext):
    await state.clear()
    t = (m.text or "").strip()
    if not t.isdigit():
        await m.answer("❌ Valid numeric ID bhejo.", reply_markup=back_kb())
        return
    await db.set_vip(int(t), True)
    await m.answer(f"✅ <code>{t}</code> ko full access mil gaya.", reply_markup=back_kb())
