import asyncio
import html

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import BaseFilter, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from .. import config, ctx, db

router = Router()
e = html.escape


class IsAdmin(BaseFilter):
    async def __call__(self, ev) -> bool:
        return bool(ev.from_user and ev.from_user.id in config.ADMIN_IDS)


router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


class A(StatesGroup):
    bc = State()
    ban = State()
    unban = State()
    fsadd = State()
    lim = State()


def btn(t, d):
    return InlineKeyboardButton(text=t, callback_data=d)


def home_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [btn("📊 Stats", "ad:stats"), btn("🌐 Providers", "ad:prov")],
        [btn("📡 Force-Sub", "ad:fs"), btn("⚙️ Limits", "ad:lim")],
        [btn("📢 Broadcast", "ad:bc"), btn("🚫 Ban", "ad:ban"), btn("✅ Unban", "ad:unban")],
    ])


BACK = InlineKeyboardMarkup(inline_keyboard=[[btn("⬅️ Back", "ad:home")]])
CANCEL = InlineKeyboardMarkup(inline_keyboard=[[btn("✖️ Cancel", "ad:home")]])


async def show(cb: CallbackQuery, text, kb):
    try:
        await cb.message.edit_text(text, reply_markup=kb, disable_web_page_preview=True)
    except TelegramBadRequest:
        pass


@router.message(Command("admin"))
async def admin(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("🛠 <b>Admin panel</b>", reply_markup=home_kb())


@router.callback_query(F.data == "ad:home")
async def home(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await show(cb, "🛠 <b>Admin panel</b>", home_kb())
    await cb.answer()


@router.callback_query(F.data == "ad:stats")
async def stats(cb: CallbackQuery):
    s = await db.stats()
    mg = ctx.manager
    ok = sum(1 for n in mg.order if mg.status(n) == "ok")
    await show(cb, f"📊 <b>Stats</b>\n👥 Users: {s['users']} (🚫 {s['banned']})\n📬 Active mailboxes: {s['active']}\n"
                   f"📧 Mails created: {s['gen']}\n📥 Messages delivered: {s['recv']}\n"
                   f"📡 Force-sub channels: {s['channels']}\n🌐 Providers OK: {ok}/{len(mg.order)}", BACK)
    await cb.answer()


# ---------- providers ----------
def prov_view():
    mg = ctx.manager
    icon = {"ok": "✅", "cooldown": "⏳", "off": "🔧", "nokey": "🔑"}
    lines, rows, row = [], [], []
    for n, p in mg.providers.items():
        st = mg.status(n)
        err = mg.health[n]["err"]
        lines.append(f"{icon[st]} <b>{p.label}</b>{' (exp)' if p.experimental else ''}" + (f" — <i>{e(err)}</i>" if err else ""))
        row.append(btn(f"{icon[st]} {p.label[:10]}", f"ad:ptog:{n}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([btn("🧪 Test all", "ad:ptest"), btn("⬅️ Back", "ad:home")])
    return "🌐 <b>Providers</b>\n" + "\n".join(lines) + "\n\nTap a provider to enable/disable.", InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "ad:prov")
async def prov(cb: CallbackQuery):
    t, kb = prov_view()
    await show(cb, t, kb)
    await cb.answer()


@router.callback_query(F.data.startswith("ad:ptog:"))
async def ptog(cb: CallbackQuery):
    await ctx.manager.toggle(cb.data.split(":", 2)[2])
    t, kb = prov_view()
    await show(cb, t, kb)
    await cb.answer("Updated")


@router.callback_query(F.data == "ad:ptest")
async def ptest(cb: CallbackQuery):
    await cb.answer("Testing… takes ~1-2 min")
    await show(cb, "🧪 Testing all providers, please wait…", None)
    res = await ctx.manager.probe_all()
    t, kb = prov_view()
    await show(cb, "🧪 Done.\n\n" + t, kb)


# ---------- force-sub ----------
async def fs_view():
    chs = await db.list_channels()
    lines = [f"• <b>{e(c['title'])}</b> <code>{c['_id']}</code> — {c['mode']}" for c in chs] or ["(no channels)"]
    rows = [[btn(f"🗑 {c['title'][:25]}", f"ad:fsdel:{c['_id']}")] for c in chs]
    rows.append([btn("➕ Add channel", "ad:fsadd"), btn("⬅️ Back", "ad:home")])
    return ("📡 <b>Force-Sub channels</b>\n" + "\n".join(lines) +
            "\n\n<b>Modes</b>\n• request — user only sends join request (NOT approved)\n"
            "• normal — user must be a member\n• auto — request is auto-approved"), InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "ad:fs")
async def fs(cb: CallbackQuery):
    t, kb = await fs_view()
    await show(cb, t, kb)
    await cb.answer()


@router.callback_query(F.data.startswith("ad:fsdel:"))
async def fsdel(cb: CallbackQuery):
    await db.del_channel(int(cb.data.split(":")[2]))
    t, kb = await fs_view()
    await show(cb, t, kb)
    await cb.answer("Removed")


@router.callback_query(F.data == "ad:fsadd")
async def fsadd(cb: CallbackQuery, state: FSMContext):
    await state.set_state(A.fsadd)
    await show(cb, "➕ Send: <code>chat_id_or_@username mode</code>\nmode = request / normal / auto\n\n"
                   "Example: <code>-1001234567890 request</code>\n(Bot must be admin in that channel with 'Invite users' permission.)", CANCEL)
    await cb.answer()


@router.message(StateFilter(A.fsadd))
async def fsadd_in(m: Message, state: FSMContext):
    parts = (m.text or "").split()
    if len(parts) != 2 or parts[1] not in ("request", "normal", "auto"):
        return await m.answer("❌ Format: <code>-100123… request</code>")
    ref = int(parts[0]) if parts[0].lstrip("-").isdigit() else parts[0]
    try:
        chat = await m.bot.get_chat(ref)
        if parts[1] in ("request", "auto"):
            link = (await m.bot.create_chat_invite_link(chat.id, name="tempmailbot", creates_join_request=True)).invite_link
        elif chat.username:
            link = f"https://t.me/{chat.username}"
        else:
            link = (await m.bot.create_chat_invite_link(chat.id, name="tempmailbot")).invite_link
    except Exception as ex:  # noqa
        return await m.answer(f"❌ Failed: {e(str(ex)[:150])}\nMake the bot admin (invite users permission) and retry.")
    await db.add_channel({"_id": chat.id, "title": chat.title or str(chat.id), "mode": parts[1],
                          "link": link, "added": db.now()})
    await state.clear()
    t, kb = await fs_view()
    await m.answer("✅ Added.\n\n" + t, reply_markup=kb)


# ---------- limits ----------
@router.callback_query(F.data == "ad:lim")
async def lim(cb: CallbackQuery, state: FSMContext):
    await state.set_state(A.lim)
    await show(cb, f"⚙️ <b>Limits</b>\nMails/day: {db.limit_mail()}\nMessages/day: {db.limit_recv()}\nMailbox life: {db.ttl_min()} min\n\n"
                   "Send new values: <code>mails recv ttl_min</code>\nExample: <code>4 15 60</code>", CANCEL)
    await cb.answer()


@router.message(StateFilter(A.lim))
async def lim_in(m: Message, state: FSMContext):
    p = (m.text or "").split()
    if len(p) != 3 or not all(x.isdigit() and int(x) > 0 for x in p):
        return await m.answer("❌ Format: <code>4 15 60</code>")
    await db.set_setting("daily_mail", int(p[0]))
    await db.set_setting("daily_recv", int(p[1]))
    await db.set_setting("ttl_min", int(p[2]))
    await state.clear()
    await m.answer("✅ Limits updated.", reply_markup=home_kb())


# ---------- ban / unban ----------
@router.callback_query(F.data.in_({"ad:ban", "ad:unban"}))
async def ban(cb: CallbackQuery, state: FSMContext):
    await state.set_state(A.ban if cb.data == "ad:ban" else A.unban)
    await show(cb, "Send the user ID:", CANCEL)
    await cb.answer()


@router.message(StateFilter(A.ban, A.unban))
async def ban_in(m: Message, state: FSMContext):
    if not (m.text or "").strip().isdigit():
        return await m.answer("❌ Send a numeric user ID.")
    flag = (await state.get_state()) == A.ban.state
    await db.set_ban(int(m.text.strip()), flag)
    await state.clear()
    await m.answer("🚫 Banned." if flag else "✅ Unbanned.", reply_markup=home_kb())


# ---------- broadcast ----------
@router.callback_query(F.data == "ad:bc")
async def bc(cb: CallbackQuery, state: FSMContext):
    await state.set_state(A.bc)
    await show(cb, "📢 Send the message to broadcast (text / photo / anything).", CANCEL)
    await cb.answer()


@router.message(StateFilter(A.bc))
async def bc_in(m: Message, state: FSMContext):
    await state.clear()
    status = await m.answer("📢 Broadcasting…")
    asyncio.create_task(_broadcast(m, status))


async def _broadcast(m: Message, status: Message):
    ok = fail = 0
    for uid in await db.user_ids():
        try:
            await m.bot.copy_message(uid, m.chat.id, m.message_id)
            ok += 1
        except TelegramRetryAfter as ex:
            await asyncio.sleep(ex.retry_after + 1)
            try:
                await m.bot.copy_message(uid, m.chat.id, m.message_id)
                ok += 1
            except Exception:  # noqa
                fail += 1
        except (TelegramForbiddenError, TelegramBadRequest):
            fail += 1
        except Exception:  # noqa
            fail += 1
        await asyncio.sleep(0.05)
    await status.edit_text(f"📢 Done. ✅ {ok} · ❌ {fail}", reply_markup=home_kb())
