"""Multi force-subscribe.

Channel modes:
  request : private/public channel with 'join request' link. User only has to SEND a request;
            the bot records it (chat_join_request update) and verifies. Request is NOT approved.
  normal  : user must actually be a member (checked with get_chat_member).
  auto    : join request link; the bot auto-approves the request, then membership counts.
"""
import logging
import time

from aiogram import Router, F
from aiogram.types import CallbackQuery, ChatJoinRequest, InlineKeyboardButton, InlineKeyboardMarkup

from . import db

log = logging.getLogger("fsub")
router = Router()
_ok_cache: dict = {}


async def _is_member(bot, chat_id, uid):
    m = await bot.get_chat_member(chat_id, uid)
    return m.status in ("creator", "administrator", "member") or (
        m.status == "restricted" and getattr(m, "is_member", False))


async def missing(bot, uid):
    t = _ok_cache.get(uid)
    if t and time.time() - t < 120:
        return []
    out = []
    for ch in await db.list_channels():
        cid = ch["_id"]
        try:
            if ch["mode"] == "request" and await db.has_join(cid, uid):
                continue
            if await _is_member(bot, cid, uid):
                continue
            out.append(ch)
        except Exception as e:  # bot not admin / chat missing -> don't block everybody
            log.warning("fsub check failed for %s: %s", cid, e)
    if not out:
        _ok_cache[uid] = time.time()
    return out


def gate_kb(chs):
    rows = []
    for c in chs:
        label = ("📨 Send request: " if c["mode"] == "request" else "📢 Join: ") + c["title"][:30]
        rows.append([InlineKeyboardButton(text=label, url=c["link"])])
    rows.append([InlineKeyboardButton(text="✅ Verify", callback_data="fs:verify")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


GATE_TEXT = ("🔒 <b>Join required</b>\n\nTo use this bot, join / send a request to the channel(s) below, "
             "then press <b>✅ Verify</b>.")


@router.chat_join_request()
async def on_join_request(req: ChatJoinRequest):
    chs = {c["_id"]: c for c in await db.list_channels()}
    ch = chs.get(req.chat.id)
    if not ch:
        return
    await db.add_join(req.chat.id, req.from_user.id)
    _ok_cache.pop(req.from_user.id, None)
    if ch["mode"] == "auto":
        try:
            await req.approve()
        except Exception as e:  # noqa
            log.warning("approve failed: %s", e)
    try:
        await req.bot.send_message(req.from_user.id, "✅ Request received! Send /start to continue.")
    except Exception:  # noqa
        pass


@router.callback_query(F.data == "fs:verify")
async def verify(cb: CallbackQuery):
    _ok_cache.pop(cb.from_user.id, None)
    left = await missing(cb.bot, cb.from_user.id)
    if left:
        await cb.answer("❌ Not done yet: " + ", ".join(c["title"][:20] for c in left), show_alert=True)
        try:
            await cb.message.edit_reply_markup(reply_markup=gate_kb(left))
        except Exception:  # noqa
            pass
        return
    await cb.answer("✅ Verified!")
    try:
        await cb.message.delete()
    except Exception:  # noqa
        pass
    from .handlers.user import welcome
    await welcome(cb.message, cb.from_user)
