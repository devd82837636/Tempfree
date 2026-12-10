from bson import json_util

from . import db

COLS = ["users", "channels", "join_requests", "settings", "support"]
_OPTS = json_util.JSONOptions(tz_aware=False)


async def make():
    data = {"version": 1, "created": db.utcnow().isoformat(), "collections": {}}
    for c in COLS:
        data["collections"][c] = [d async for d in db.db[c].find({})]
    return json_util.dumps(data).encode()


async def restore(raw: bytes):
    data = json_util.loads(raw.decode(), json_options=_OPTS)
    cols = data.get("collections") if isinstance(data, dict) else None
    if data.get("version") != 1 or not isinstance(cols, dict):
        raise ValueError("Ye valid backup file nahi hai")
    for c in COLS:  # validate everything BEFORE deleting anything
        if c in cols and not (isinstance(cols[c], list) and all(isinstance(x, dict) and "_id" in x for x in cols[c])):
            raise ValueError(f"Backup me '{c}' corrupt hai")
    counts = {}
    for c in COLS:
        if c not in cols:
            continue
        await db.db[c].delete_many({})
        if cols[c]:
            await db.db[c].insert_many(cols[c])
        counts[c] = len(cols[c])
    await db.load_settings()
    await db.load_vip()
    return counts
