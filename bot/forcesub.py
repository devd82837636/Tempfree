import logging
import time

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from . import db

log = logging.getLogger(__name__)
_ok = {}  # uid -> last successful verification time (5 min cache, saves API calls)


async def _joined(bot, ch, uid):
    try:
        m = await bot.get_chat_member(ch["_id"], uid)
        if m.status in ("creator", "administrator", "member"):
            return True
        if m.status == "restricted" and getattr(m, "is_member", False):
            return True
    except Exception as e:
        log.warning("get_chat_member failed for %s (is bot admin there?): %s", ch["_id"], e)
    # "request" channels: a pending join request (never approved by us) is enough
    if ch.get("mode") == "request" and await db.has_join_request(uid, ch["_id"]):
        return True
    return False


async def missing(bot, uid):
    if time.time() - _ok.get(uid, 0) < 300:
        return []
    out = [ch for ch in await db.list_channels() if not await _joined(bot, ch, uid)]
    if not out:
        _ok[uid] = time.time()
    return out


def clear_cache():
    _ok.clear()


def keyboard(chs):
    rows = []
    for ch in chs:
        tag = "📩 Request" if ch.get("mode") == "request" else "➕ Join"
        rows.append([InlineKeyboardButton(text=f"{tag}: {ch['title']}", url=ch["link"])])
    rows.append([InlineKeyboardButton(text="✅ Verify", callback_data="fs:verify")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


PROMPT = ("🔒 <b>Bot use karne ke liye pehle neeche ke channels join / request karo</b>,\n"
          "phir <b>✅ Verify</b> dabao.")
