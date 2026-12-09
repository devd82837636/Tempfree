from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument

from . import config

D = None
BANNED: set = set()
KNOWN: set = set()
_settings: dict = {}


def now():
    return datetime.now(timezone.utc)


def today():
    return datetime.now(config.IST).strftime("%Y-%m-%d")


async def init():
    global D
    client = AsyncIOMotorClient(config.MONGO_URI, tz_aware=True, serverSelectionTimeoutMS=10000)
    D = client[config.DB_NAME]
    await D.mailboxes.create_index([("active", 1), ("next_poll", 1)])
    await D.mailboxes.create_index("user_id")
    await D.messages.create_index("created", expireAfterSeconds=86400)  # mails auto-deleted after 24h
    await D.messages.create_index([("user_id", 1), ("created", -1)])
    await D.joins.create_index([("chat_id", 1), ("user_id", 1)], unique=True)
    doc = await D.settings.find_one({"_id": "main"}) or {}
    _settings.clear()
    _settings.update(doc)
    async for u in D.users.find({"banned": True}, {"_id": 1}):
        BANNED.add(u["_id"])


# ---------- settings ----------
def setting(key, default=None):
    return _settings.get(key, default)


async def set_setting(key, val):
    _settings[key] = val
    await D.settings.update_one({"_id": "main"}, {"$set": {key: val}}, upsert=True)


def limit_mail():
    return int(setting("daily_mail", config.DAILY_MAIL_LIMIT))


def limit_recv():
    return int(setting("daily_recv", config.DAILY_RECV_LIMIT))


def ttl_min():
    return int(setting("ttl_min", config.MAIL_TTL_MIN))


# ---------- users ----------
async def ensure_user(u):
    if u.id in KNOWN:
        return False
    r = await D.users.update_one(
        {"_id": u.id},
        {"$setOnInsert": {"joined": now(), "day": today(), "gen": 0, "recv": 0, "banned": False},
         "$set": {"name": u.full_name, "username": u.username}},
        upsert=True,
    )
    KNOWN.add(u.id)
    return r.upserted_id is not None


async def set_ban(uid: int, flag: bool):
    await D.users.update_one({"_id": uid}, {"$set": {"banned": flag}}, upsert=True)
    (BANNED.add if flag else BANNED.discard)(uid)


async def user_ids():
    return [u["_id"] async for u in D.users.find({"banned": {"$ne": True}}, {"_id": 1})]


async def usage(uid: int):
    u = await D.users.find_one({"_id": uid}) or {}
    if u.get("day") != today():
        return {"gen": 0, "recv": 0}
    return {"gen": u.get("gen", 0), "recv": u.get("recv", 0)}


async def reserve_gen(uid: int, limit: int) -> bool:
    day = today()
    u = await D.users.find_one_and_update(
        {"_id": uid, "day": day, "gen": {"$lt": limit}}, {"$inc": {"gen": 1}},
        return_document=ReturnDocument.AFTER)
    if u:
        return True
    r = await D.users.update_one({"_id": uid, "day": {"$ne": day}},
                                 {"$set": {"day": day, "gen": 1, "recv": 0, "warned": False}})
    return r.modified_count == 1


async def refund_gen(uid: int):
    await D.users.update_one({"_id": uid, "day": today(), "gen": {"$gt": 0}}, {"$inc": {"gen": -1}})


async def reserve_recv(uid: int, limit: int) -> str:
    day = today()
    u = await D.users.find_one_and_update(
        {"_id": uid, "day": day, "recv": {"$lt": limit}}, {"$inc": {"recv": 1}})
    if u:
        return "ok"
    r = await D.users.update_one({"_id": uid, "day": {"$ne": day}},
                                 {"$set": {"day": day, "gen": 0, "recv": 1, "warned": False}})
    if r.modified_count:
        return "ok"
    w = await D.users.update_one({"_id": uid, "warned": {"$ne": True}}, {"$set": {"warned": True}})
    return "limit_first" if w.modified_count else "limit"


# ---------- mailboxes ----------
async def insert_box(doc):
    r = await D.mailboxes.insert_one(doc)
    doc["_id"] = r.inserted_id
    return doc


async def active_box(uid: int):
    return await D.mailboxes.find_one({"user_id": uid, "active": True}, sort=[("created", -1)])


async def due_boxes(ts, limit=60):
    return await D.mailboxes.find({"active": True, "next_poll": {"$lte": ts}}).sort("next_poll", 1).to_list(limit)


async def update_box(box_id, sets=None, add_seen=None):
    upd = {}
    if sets:
        upd["$set"] = sets
    if add_seen:
        upd["$addToSet"] = {"seen": {"$each": add_seen}}
    if upd:
        await D.mailboxes.update_one({"_id": box_id}, upd)


async def deactivate_user_boxes(uid: int):
    olds = await D.mailboxes.find({"user_id": uid, "active": True}).to_list(10)
    if olds:
        await D.mailboxes.update_many({"user_id": uid, "active": True}, {"$set": {"active": False}})
    return olds


async def history(uid: int, n=10):
    return await D.mailboxes.find({"user_id": uid}).sort("created", -1).to_list(n)


async def nudge(uid: int, min_gap: int):
    ts = now()
    await D.mailboxes.update_one(
        {"user_id": uid, "active": True, "last_poll": {"$lte": ts.timestamp() - min_gap}},
        {"$set": {"next_poll": ts}})


# ---------- messages ----------
async def save_msg(doc):
    await D.messages.insert_one(doc)


async def list_msgs(uid: int, n=10):
    return await D.messages.find({"user_id": uid}).sort("created", -1).to_list(n)


# ---------- force-sub ----------
async def list_channels():
    return await D.channels.find({}).sort("added", 1).to_list(50)


async def add_channel(doc):
    await D.channels.replace_one({"_id": doc["_id"]}, doc, upsert=True)


async def del_channel(chat_id: int):
    await D.channels.delete_one({"_id": chat_id})


async def add_join(chat_id: int, uid: int):
    await D.joins.update_one({"chat_id": chat_id, "user_id": uid}, {"$set": {"ts": now()}}, upsert=True)


async def has_join(chat_id: int, uid: int) -> bool:
    return await D.joins.find_one({"chat_id": chat_id, "user_id": uid}) is not None


# ---------- stats ----------
async def inc_stat(key: str, n=1):
    await D.settings.update_one({"_id": "stats"}, {"$inc": {key: n}}, upsert=True)


async def stats():
    s = await D.settings.find_one({"_id": "stats"}) or {}
    return {
        "users": await D.users.count_documents({}),
        "banned": len(BANNED),
        "active": await D.mailboxes.count_documents({"active": True}),
        "gen": s.get("gen", 0),
        "recv": s.get("recv", 0),
        "channels": await D.channels.count_documents({}),
    }
