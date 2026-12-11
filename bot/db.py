import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from motor.motor_asyncio import AsyncIOMotorClient

from . import config

log = logging.getLogger(__name__)
_client = AsyncIOMotorClient(config.MONGO_URI, serverSelectionTimeoutMS=15000) if config.MONGO_URI else None
db = _client[config.MONGO_DB] if _client else None

if db is not None:
    users, mailboxes, messages = db.users, db.mailboxes, db.messages
    channels, joinreq, settings = db.channels, db.join_requests, db.settings
    support = db.support

_S = {}
_VIP = set()  # users with hidden unlimited access


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def today():
    return datetime.now(ZoneInfo(config.TZ)).strftime("%Y-%m-%d")


async def init():
    await mailboxes.create_index([("active", 1), ("next_poll", 1)])
    await mailboxes.create_index("user_id")
    await messages.create_index("created_at", expireAfterSeconds=86400)
    await messages.create_index("user_id")
    await joinreq.create_index([("user_id", 1), ("chat_id", 1)], unique=True)
    await load_settings()
    await load_vip()


# ---------- settings (admin editable) ----------
async def load_settings():
    d = await settings.find_one({"_id": "main"}) or {}
    _S.update(
        daily_gen=d.get("daily_gen", config.DAILY_GEN_LIMIT),
        daily_recv=d.get("daily_recv", config.DAILY_RECV_LIMIT),
        disabled=d.get("disabled", []),
    )


def S():
    return _S


async def set_setting(key, value):
    await settings.update_one({"_id": "main"}, {"$set": {key: value}}, upsert=True)
    _S[key] = value


# ---------- hidden full access ----------
async def load_vip():
    _VIP.clear()
    async for u in users.find({"vip": True}, {"_id": 1}):
        _VIP.add(u["_id"])


def is_unlimited(uid):
    return uid in config.ADMIN_IDS or uid in _VIP


def vip_ids():
    return sorted(_VIP)


async def set_vip(uid, flag):
    await users.update_one(
        {"_id": uid},
        {"$set": {"vip": flag}, "$setOnInsert": {"joined": utcnow(), "banned": False}},
        upsert=True,
    )
    if flag:
        _VIP.add(uid)
    else:
        _VIP.discard(uid)


# ---------- users ----------
async def upsert_user(u, ref=None):
    """Returns True if this user is new."""
    ins = {"joined": utcnow(), "banned": False}
    if ref:
        ins["ref_by"] = ref
    r = await users.update_one(
        {"_id": u.id},
        {"$set": {"name": u.full_name, "username": u.username}, "$setOnInsert": ins},
        upsert=True,
    )
    return r.upserted_id is not None


async def user_exists(uid):
    return await users.count_documents({"_id": uid}, limit=1) > 0


async def get_user(uid):
    return await users.find_one({"_id": uid})


async def find_user(key):
    key = key.strip()
    if key.isdigit():
        return await get_user(int(key))
    return await users.find_one({"username": key.lstrip("@")})


async def limits_for(uid):
    """(gen_limit, recv_limit) for today. None = unlimited."""
    if is_unlimited(uid):
        return None, None
    u = await users.find_one({"_id": uid}, {"boost_until": 1}) or {}
    bu = u.get("boost_until")
    if bu and bu > utcnow():
        return config.BOOST_GEN, config.BOOST_RECV
    return _S["daily_gen"], _S["daily_recv"]


async def boost_until(uid):
    u = await users.find_one({"_id": uid}, {"boost_until": 1}) or {}
    bu = u.get("boost_until")
    return bu if bu and bu > utcnow() else None


async def credit_referral(uid):
    """Called once the invited user passed force-sub. Returns (referrer_id, boost_until) or None."""
    r = await users.find_one_and_update(
        {"_id": uid, "ref_by": {"$exists": True}, "ref_credited": {"$ne": True}},
        {"$set": {"ref_credited": True}})
    if not r:
        return None
    ref = r["ref_by"]
    now = utcnow()
    cur = (await users.find_one({"_id": ref}, {"boost_until": 1}) or {}).get("boost_until")
    until = max(now, cur or now) + timedelta(days=config.BOOST_DAYS)
    await users.update_one({"_id": ref}, {"$set": {"boost_until": until}, "$inc": {"ref_count": 1}})
    return ref, until


async def add_support(uid, text):
    await support.insert_one({"user_id": uid, "text": text[:3000], "at": utcnow()})


async def is_banned(uid):
    u = await users.find_one({"_id": uid}, {"banned": 1})
    return bool(u and u.get("banned"))


async def set_ban(uid, flag):
    r = await users.update_one({"_id": uid}, {"$set": {"banned": flag}})
    return r.matched_count > 0


async def all_user_ids():
    return [u["_id"] async for u in users.find({"banned": {"$ne": True}}, {"_id": 1})]


async def used(uid, kind):
    u = await users.find_one({"_id": uid}) or {}
    return u.get(f"{kind}_count", 0) if u.get(f"{kind}_day") == today() else 0


async def bump(uid, kind):
    t = today()
    u = await users.find_one({"_id": uid}) or {}
    if u.get(f"{kind}_day") != t:
        await users.update_one({"_id": uid}, {"$set": {f"{kind}_day": t, f"{kind}_count": 1}}, upsert=True)
    else:
        await users.update_one({"_id": uid}, {"$inc": {f"{kind}_count": 1}})


async def recv_notified(uid):
    u = await users.find_one({"_id": uid}, {"recv_notified_day": 1}) or {}
    return u.get("recv_notified_day") == today()


async def set_recv_notified(uid):
    await users.update_one({"_id": uid}, {"$set": {"recv_notified_day": today()}})


# ---------- mailboxes ----------
async def add_mailbox(user_id, provider, address, creds, first_poll_in):
    now = utcnow()
    doc = {
        "user_id": user_id, "provider": provider, "address": address, "creds": creds,
        "created_at": now, "expires_at": now + timedelta(minutes=config.MAIL_TTL_MIN),
        "next_poll": now + timedelta(seconds=first_poll_in), "active": True, "seen": [],
    }
    r = await mailboxes.insert_one(doc)
    doc["_id"] = r.inserted_id
    return doc


async def due_mailboxes(limit=200, skip_providers=()):
    q = {"active": True, "next_poll": {"$lte": utcnow()}}
    if skip_providers:
        q["provider"] = {"$nin": list(skip_providers)}
    return await mailboxes.find(q).sort("next_poll", 1).limit(limit).to_list(limit)


async def get_mailbox(mid):
    return await mailboxes.find_one({"_id": mid})


async def set_next_poll(mid, when):
    await mailboxes.update_one({"_id": mid}, {"$set": {"next_poll": when, "last_poll": utcnow()}})


async def add_seen(mid, msg_id):
    await mailboxes.update_one({"_id": mid}, {"$addToSet": {"seen": msg_id}})


async def deactivate(mid):
    await mailboxes.update_one({"_id": mid}, {"$set": {"active": False}})


async def deactivate_user(uid):
    r = await mailboxes.update_many({"user_id": uid, "active": True}, {"$set": {"active": False}})
    return r.modified_count


async def user_active(uid):
    return await mailboxes.find({"user_id": uid, "active": True, "expires_at": {"$gt": utcnow()}}).to_list(20)


async def count_active():
    return await mailboxes.count_documents({"active": True})


async def extend_user(uid, max_ext=3):
    n = 0
    for b in await user_active(uid):
        if b.get("ext", 0) >= max_ext:
            continue
        await mailboxes.update_one(
            {"_id": b["_id"]},
            {"$set": {"expires_at": b["expires_at"] + timedelta(minutes=config.MAIL_TTL_MIN)}, "$inc": {"ext": 1}})
        n += 1
    return n


async def top_referrers(n=10):
    return await users.find({"ref_count": {"$gt": 0}}, {"name": 1, "ref_count": 1}).sort("ref_count", -1).limit(n).to_list(n)


# ---------- stored messages (24h TTL) ----------
async def store_message(uid, address, sender, subject, body):
    await messages.insert_one({"user_id": uid, "address": address, "sender": sender,
                               "subject": subject, "body": body[:3500], "created_at": utcnow()})


async def recent_messages(uid, n=5):
    return await messages.find({"user_id": uid}).sort("created_at", -1).limit(n).to_list(n)


# ---------- force-sub ----------
async def list_channels():
    return await channels.find({}).to_list(50)


async def add_channel(doc):
    await channels.replace_one({"_id": doc["_id"]}, doc, upsert=True)


async def del_channel(chat_id):
    await channels.delete_one({"_id": chat_id})
    await joinreq.delete_many({"chat_id": chat_id})


async def add_join_request(uid, chat_id):
    await joinreq.update_one({"user_id": uid, "chat_id": chat_id},
                             {"$set": {"at": utcnow()}}, upsert=True)


async def has_join_request(uid, chat_id):
    return await joinreq.find_one({"user_id": uid, "chat_id": chat_id}) is not None
