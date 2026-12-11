"""Extra admin features: userinfo, broadcast cmd, reply, api keys, backup, restore."""
import asyncio
import logging
import os

from aiogram import F, Router
from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from . import backup, config, db, providers, report
from .handlers_admin import IsAdmin, back_kb
from .manager import Manager
from .utils import esc, ist

log = logging.getLogger(__name__)
router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
_pending = {}  # admin_id -> file_id waiting for restore confirmation


class B(StatesGroup):
    uinfo = State()
    reply = State()
    restore = State()


# ---------------- daily report ----------------
@router.message(Command("report"))
async def report_cmd(m: Message, manager: Manager):
    await m.answer(await report.build(manager))


@router.callback_query(F.data == "adm:report")
async def report_cb(cb: CallbackQuery, manager: Manager):
    await cb.answer()
    await cb.message.answer(await report.build(manager), reply_markup=back_kb())


# ---------------- user info ----------------
async def info_text(arg):
    u = await db.find_user(arg)
    if not u:
        return None
    uid = u["_id"]
    now = db.utcnow()
    gl, rl = await db.limits_for(uid)
    bu = u.get("boost_until")
    boost = f"✅ till {ist(bu)}" if bu and bu > now else "❌"
    return (
        f"👤 <b>User Info</b>\n🆔 <code>{uid}</code>\n"
        f"📛 {esc(u.get('name', '?'))} · @{esc(u.get('username') or '-')}\n"
        f"📅 Joined: {ist(u['joined']) if u.get('joined') else '?'}\n"
        f"🚫 Banned: {'yes' if u.get('banned') else 'no'}\n"
        f"🎁 Full access: {'yes' if db.is_unlimited(uid) else 'no'}\n"
        f"🚀 Boost: {boost}\n"
        f"🔗 Referrals done: {u.get('ref_count', 0)} · Invited by: {u.get('ref_by', '-')}\n"
        f"📧 Today created: {await db.used(uid, 'gen')}/{gl if gl is not None else '∞'}\n"
        f"📩 Today received: {await db.used(uid, 'recv')}/{rl if rl is not None else '∞'}\n"
        f"📬 Active mails: {len(await db.user_active(uid))} · Total created: {await db.mailboxes.count_documents({'user_id': uid})}"
    )


@router.message(Command("userinfo"))
async def userinfo_cmd(m: Message, command: CommandObject):
    if not command.args:
        await m.answer("Use: <code>/userinfo 123456789</code> ya <code>/userinfo @username</code>")
        return
    await m.answer(await info_text(command.args) or "❌ User nahi mila.")


@router.callback_query(F.data == "adm:uinfo")
async def uinfo_ask(cb: CallbackQuery, state: FSMContext):
    await state.set_state(B.uinfo)
    await cb.message.edit_text("User ID ya @username bhejo. Cancel: /cancel")
    await cb.answer()


@router.message(B.uinfo)
async def uinfo_in(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(await info_text(m.text or "") or "❌ User nahi mila.", reply_markup=back_kb())


# ---------------- broadcast (typed) ----------------
@router.message(Command("broadcast"))
async def broadcast_cmd(m: Message, command: CommandObject):
    src, text = m.reply_to_message, command.args
    if not src and not text:
        await m.answer("Use: <code>/broadcast text</code> ya kisi message pe reply karke <code>/broadcast</code>")
        return
    ids = await db.all_user_ids()
    status = await m.answer(f"Sending to {len(ids)} users…")
    ok = fail = 0
    for uid in ids:
        for attempt in (1, 2):
            try:
                if src:
                    await src.copy_to(uid)
                else:
                    await m.bot.send_message(uid, text, parse_mode=None)
                ok += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
            except Exception:
                fail += 1
                break
        await asyncio.sleep(0.05)
    await status.edit_text(f"✅ Broadcast done\nSent: {ok}\nFailed: {fail}")


# ---------------- reply to support ----------------
async def send_reply(bot, uid, text):
    try:
        await bot.send_message(uid, f"💬 <b>Support reply</b>\n\n{esc(text)}")
        return True
    except Exception as e:
        log.warning("reply failed %s: %s", uid, e)
        return False


@router.message(Command("reply"))
async def reply_cmd(m: Message, command: CommandObject):
    parts = (command.args or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[0].isdigit():
        await m.answer("Use: <code>/reply user_id text</code>")
        return
    ok = await send_reply(m.bot, int(parts[0]), parts[1])
    await m.answer("✅ Bhej diya." if ok else "❌ Nahi gaya (user ne bot block kiya ho sakta hai).")


@router.callback_query(F.data == "adm:reply")
async def reply_ask(cb: CallbackQuery, state: FSMContext):
    await state.set_state(B.reply)
    await cb.message.edit_text("Format: <code>user_id text</code>\nExample: <code>123456789 Aapka issue fix ho gaya</code>\nCancel: /cancel")
    await cb.answer()


@router.message(B.reply)
async def reply_in(m: Message, state: FSMContext):
    await state.clear()
    parts = (m.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[0].isdigit():
        await m.answer("❌ Format galat. <code>user_id text</code>", reply_markup=back_kb())
        return
    ok = await send_reply(m.bot, int(parts[0]), parts[1])
    await m.answer("✅ Bhej diya." if ok else "❌ Nahi gaya.", reply_markup=back_kb())


# ---------------- api keys ----------------
def _mask(v):
    return f"{v[:4]}…{v[-3:]}" if len(v) > 10 else "•••"


def keys_text():
    rows = []
    for k in ("BOT_TOKEN", "MONGO_URI"):
        rows.append(f"{'✅' if os.getenv(k) else '❌'} <code>{k}</code> — {'set' if os.getenv(k) else 'missing'}")
    for k in ("MAILSAC_KEY", "TESTMAIL_KEY", "TESTMAIL_NAMESPACE", "DROPMAIL_TOKEN"):
        v = os.getenv(k, "")
        rows.append(f"{'✅' if v else '❌'} <code>{k}</code> — {_mask(v) if v else 'not set'}")
    prov = [f"{'🟢' if p.available() else '🔑'} {p.label}" for p in providers.ALL if p.key_env]
    return ("🔑 <b>API Keys</b>\n" + "\n".join(rows) + "\n\n<b>Key-based providers</b>\n" + "\n".join(prov)
            + "\n\n<i>Keys badalne ke liye Render → Environment me edit karke redeploy karo.</i>")


@router.message(Command("api_keys"))
async def keys_cmd(m: Message):
    await m.answer(keys_text())


@router.callback_query(F.data == "adm:keys")
async def keys_cb(cb: CallbackQuery):
    await cb.message.edit_text(keys_text(), reply_markup=back_kb())
    await cb.answer()


# ---------------- backup / restore ----------------
async def send_backup(m: Message):
    raw = await backup.make()
    name = f"tempmail_backup_{db.today()}.json"
    await m.answer_document(BufferedInputFile(raw, filename=name),
                            caption=f"💾 Backup ({len(raw) // 1024} KB)\nRestore: is file pe reply karke /restore")


@router.message(Command("backup"))
async def backup_cmd(m: Message):
    await send_backup(m)


@router.callback_query(F.data == "adm:backup")
async def backup_cb(cb: CallbackQuery):
    await cb.answer("Backup bana raha hu…")
    await send_backup(cb.message)


async def ask_restore(m: Message, doc):
    if not doc.file_name or not doc.file_name.endswith(".json") or (doc.file_size or 0) > 15_000_000:
        await m.answer("❌ Sirf bot ki di hui .json backup file (max 15MB) chalegi.")
        return
    _pending[m.from_user.id] = doc.file_id
    b = InlineKeyboardBuilder()
    b.button(text="✅ Haan, restore karo", callback_data="adm:rconfirm")
    b.button(text="❌ Cancel", callback_data="adm:rcancel")
    b.adjust(1)
    await m.answer("⚠️ <b>Ye current users/channels/settings ko backup se REPLACE kar dega.</b>\nPakka?", reply_markup=b.as_markup())


@router.message(Command("restore"))
async def restore_cmd(m: Message):
    doc = m.reply_to_message.document if m.reply_to_message else None
    if not doc:
        await m.answer("Backup file pe <b>reply</b> karke /restore likho.")
        return
    await ask_restore(m, doc)


@router.callback_query(F.data == "adm:restore")
async def restore_ask(cb: CallbackQuery, state: FSMContext):
    await state.set_state(B.restore)
    await cb.message.edit_text("Backup <b>.json</b> file yahan bhejo. Cancel: /cancel")
    await cb.answer()


@router.message(B.restore, F.document)
async def restore_file(m: Message, state: FSMContext):
    await state.clear()
    await ask_restore(m, m.document)


@router.callback_query(F.data == "adm:rcancel")
async def restore_cancel(cb: CallbackQuery):
    _pending.pop(cb.from_user.id, None)
    await cb.message.edit_text("Restore cancelled.", reply_markup=back_kb())
    await cb.answer()


@router.callback_query(F.data == "adm:rconfirm")
async def restore_go(cb: CallbackQuery):
    fid = _pending.pop(cb.from_user.id, None)
    if not fid:
        await cb.answer("Session expire. Dobara file bhejo.", show_alert=True)
        return
    await cb.answer("Restoring…")
    try:
        buf = await cb.bot.download(fid)
        counts = await backup.restore(buf.read())
    except Exception as e:
        await cb.message.edit_text(f"❌ Restore fail: {esc(str(e))}", reply_markup=back_kb())
        return
    from . import forcesub
    forcesub.clear_cache()
    await cb.message.edit_text("✅ Restore ho gaya\n" + "\n".join(f"• {k}: {v}" for k, v in counts.items()),
                               reply_markup=back_kb())
