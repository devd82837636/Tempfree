"""Admin daily report. Roz 11:55 PM IST pe auto, aur kabhi bhi /report se."""
import asyncio
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import config, db, providers

log = logging.getLogger(__name__)
REPORT_AT = (23, 55)  # din khatam hone se thoda pehle, kyunki raat 12 baje counters reset hote hain


def _day_start():
    """Aaj 12 AM IST, UTC (naive) me."""
    local = datetime.now(ZoneInfo(config.TZ)).replace(hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


async def _total(kind):
    rows = await db.users.aggregate([
        {"$match": {f"{kind}_day": db.today()}},
        {"$group": {"_id": None, "n": {"$sum": f"${kind}_count"}}},
    ]).to_list(1)
    return rows[0]["n"] if rows else 0


async def build(manager):
    start, today = _day_start(), db.today()
    count = db.users.count_documents
    total = await count({})
    new = await count({"joined": {"$gte": start}})
    new_ref = await count({"joined": {"$gte": start}, "ref_credited": True})
    active = await count({"$or": [{"gen_day": today}, {"recv_day": today}]})
    banned = await count({"banned": True})
    boosted = await count({"boost_until": {"$gt": db.utcnow()}})
    support = await db.support.count_documents({"at": {"$gte": start}})

    # provider wise: aaj kitne mail bane, aur kitno me kam se kam ek message aaya
    rows = await db.mailboxes.aggregate([
        {"$match": {"created_at": {"$gte": start}}},
        {"$group": {"_id": "$provider", "made": {"$sum": 1},
                    "got": {"$sum": {"$cond": [{"$gt": [{"$size": {"$ifNull": ["$seen", []]}}, 0]}, 1, 0]}}}},
        {"$sort": {"made": -1}},
    ]).to_list(50)
    lines = []
    for r in rows:
        p = providers.BY_NAME.get(r["_id"])
        lines.append(f"• {p.label if p else r['_id']}: {r['made']} bane, {r['got']} me mail aayi")

    paused = [p.label for p in providers.ALL if manager.cooling(p)]
    off = [p.label for p in providers.ALL if p.name in db.S().get("disabled", [])]

    return (
        f"📈 <b>Daily Report</b> · {today}\n\n"
        f"👥 Total users: <b>{total}</b> (aaj naye: {new}, referral se: {new_ref})\n"
        f"🟢 Aaj active: <b>{active}</b>\n"
        f"📧 Mails bane: <b>{await _total('gen')}</b>\n"
        f"📩 Messages aaye: <b>{await _total('recv')}</b>\n"
        f"📬 Abhi active mailboxes: {await db.count_active()}\n"
        f"🚀 Boosted: {boosted} · 🚫 Banned: {banned} · 🆘 Support msgs: {support}\n\n"
        f"🌐 <b>Providers (aaj)</b>\n" + ("\n".join(lines) or "Aaj koi mail nahi bana.")
        + f"\n\n🟡 Paused: {', '.join(paused) or '-'}\n⛔ Admin off: {', '.join(off) or '-'}"
    )


async def run(bot, manager):
    """AUTO_REPORT=0 se band. Din me ek hi baar bhejta hai, restart hone par bhi."""
    while True:
        await asyncio.sleep(60)
        try:
            now = datetime.now(ZoneInfo(config.TZ))
            if (now.hour, now.minute) < REPORT_AT:
                continue
            today = db.today()
            saved = await db.settings.find_one({"_id": "main"}) or {}
            if saved.get("last_report") == today:
                continue
            text = await build(manager)
            await db.set_setting("last_report", today)
            for aid in config.ADMIN_IDS:
                try:
                    await bot.send_message(aid, text)
                except Exception as e:
                    log.warning("report send failed %s: %s", aid, e)
        except Exception:
            log.exception("daily report failed")
