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
async def upsert_user(u):
    await users.update_one(
        {"_id": u.id},
        {"$set": {"name": u.full_name, "username": u.username},
         "$setOnInsert": {"joined": utcnow(), "banned": False}},
        upsert=True,
    )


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


async def due_mailboxes(limit=20):
    cur = mailboxes.find({"active": True, "next_poll": {"$lte": utcnow()}}).limit(limit)
    return await cur.to_list(limit)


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
