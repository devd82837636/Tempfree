"""Mailbox manager: round-robin provider rotation + polling throttle.

THROTTLE RULES (so small-quota providers don't die):
  * a mailbox is never polled faster than MIN_POLL_SECONDS (default 15s, hard floor 10s)
  * polling slows down with mailbox age: 15s (first 3 min) -> 30s -> 60s -> 120s
  * every HTTP call of a provider passes a per-provider Gate (min gap between requests,
    shared by providers living on the same server, e.g. catchmail/mailistry/zeppost)
  * HTTP 429 -> the whole provider is paused for Retry-After seconds
  * failing mailboxes back off exponentially; provider creation failures open a circuit breaker
  * only ONE active mailbox per user (new mail replaces old one) and mailboxes expire (TTL)
"""
import asyncio
import logging
import random
import time
from datetime import timedelta

from . import config, db
from .providers import build_providers
from .providers.base import RateLimited

log = logging.getLogger("manager")


class NoProvider(Exception):
    pass


class Manager:
    def __init__(self, bot, session):
        self.bot, self.s = bot, session
        self.providers = build_providers()
        self.order = list(self.providers)
        self.rr = 0
        self.disabled = set()
        self.health = {n: {"fails": 0, "until": 0.0, "err": ""} for n in self.order}
        self.inflight = set()
        self.pending = {n: 0 for n in self.order}
        self.on_mail = None    # async (user_id, box, msg)
        self.on_notice = None  # async (user_id, text)
        self._task = None

    async def start(self):
        self.rr = int(db.setting("rr", 0)) % len(self.order)
        self.disabled = set(db.setting("disabled", []))
        self._task = asyncio.create_task(self._loop())

    # ---------- provider state ----------
    def status(self, name):
        p, h = self.providers[name], self.health[name]
        if p.needs_key and not p.available():
            return "nokey"
        if name in self.disabled:
            return "off"
        if h["until"] > time.monotonic() or p.gate.blocked():
            return "cooldown"
        return "ok"

    def usable(self, name):
        return self.status(name) == "ok"

    async def toggle(self, name):
        if name in self.disabled:
            self.disabled.discard(name)
        else:
            self.disabled.add(name)
        await db.set_setting("disabled", sorted(self.disabled))
        return name not in self.disabled

    def _fail(self, name, err):
        h = self.health[name]
        if isinstance(err, RateLimited):
            self.providers[name].gate.block(min(err.retry_after, 600))
        h["fails"] += 1
        h["err"] = str(err)[:80]
        if h["fails"] >= 2:  # circuit breaker: 5 min, 10, 20 ... max 1h
            h["until"] = time.monotonic() + min(3600, 300 * 2 ** (h["fails"] - 2))
        log.warning("provider %s failed (%s): %s", name, h["fails"], err)

    def _ok(self, name):
        self.health[name].update(fails=0, until=0.0, err="")

    # ---------- create (round robin) ----------
    async def create_mailbox(self, uid):
        n, tried, last = len(self.order), 0, None
        for i in range(n):
            idx = (self.rr + i) % n
            name = self.order[idx]
            if not self.usable(name):
                continue
            if tried >= 4:
                break
            tried += 1
            p = self.providers[name]
            try:
                r = await asyncio.wait_for(p.create(self.s), timeout=30)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa
                self._fail(name, e)
                last = e
                continue
            self._ok(name)
            self.rr = (idx + 1) % n
            await db.set_setting("rr", self.rr)
            for old in await db.deactivate_user_boxes(uid):
                asyncio.create_task(self._safe_delete(old))
            ts = db.now()
            box = await db.insert_box({
                "user_id": uid, "address": r["address"], "provider": name, "data": r.get("data", {}),
                "created": ts, "expires": ts + timedelta(minutes=db.ttl_min()), "active": True,
                "seen": [], "next_poll": ts + timedelta(seconds=config.MIN_POLL_SECONDS),
                "fails": 0, "last_poll": 0, "last_msg": None})
            await db.inc_stat("gen")
            return box
        raise NoProvider(str(last or "no provider available"))

    async def _safe_delete(self, box):
        try:
            await asyncio.wait_for(self.providers[box["provider"]].delete(self.s, box), timeout=15)
        except Exception:  # noqa
            pass

    # ---------- polling ----------
    def interval(self, box, got_msg=False):
        age = (db.now() - box["created"]).total_seconds()
        lm = box.get("last_msg")
        m = config.MIN_POLL_SECONDS
        if got_msg or (lm and (db.now() - lm).total_seconds() < 120) or age < 180:
            base = m
        elif age < 900:
            base = max(m, 30)
        elif age < 2400:
            base = max(m, 60)
        else:
            base = max(m, 120)
        return base * random.uniform(1.0, 1.3)

    async def _loop(self):
        while True:
            try:
                for b in await db.due_boxes(db.now()):
                    name = b["provider"]
                    if b["_id"] in self.inflight or name not in self.providers:
                        continue
                    if self.pending[name] >= 25:  # don't queue endlessly behind a slow provider
                        continue
                    self.inflight.add(b["_id"])
                    self.pending[name] += 1
                    asyncio.create_task(self._poll(b))
            except Exception:  # noqa
                log.exception("loop error")
            await asyncio.sleep(3)

    async def _expire(self, b):
        await db.update_box(b["_id"], {"active": False})
        asyncio.create_task(self._safe_delete(b))
        if self.on_notice:
            await self.on_notice(b["user_id"], f"⌛ Your mailbox <code>{b['address']}</code> has expired.\nTap <b>📧 New Mail</b> for a fresh one.")

    async def _poll(self, b):
        name, uid = b["provider"], b["user_id"]
        try:
            ts = db.now()
            if b["expires"] <= ts:
                return await self._expire(b)
            p = self.providers[name]
            if self.status(name) in ("off", "cooldown", "nokey") and p.gate.blocked():
                await db.update_box(b["_id"], {"next_poll": ts + timedelta(seconds=45)})
                return
            try:
                new = await asyncio.wait_for(p.fetch(self.s, b, set(b.get("seen", []))), timeout=40)
            except RateLimited as e:
                p.gate.block(min(e.retry_after, 600))
                await db.update_box(b["_id"], {"next_poll": ts + timedelta(seconds=max(30, e.retry_after))})
                return
            except Exception as e:  # noqa
                fails = b.get("fails", 0) + 1
                if fails >= 8:
                    await db.update_box(b["_id"], {"active": False})
                    if self.on_notice:
                        await self.on_notice(uid, f"⚠️ Mailbox <code>{b['address']}</code> stopped working. Tap <b>📧 New Mail</b> for a new one.")
                    return
                wait = min(600, self.interval(b) * 2 ** fails)
                await db.update_box(b["_id"], {"fails": fails, "last_poll": ts.timestamp(),
                                               "next_poll": ts + timedelta(seconds=wait)})
                log.warning("poll %s failed: %s", name, e)
                return
            ids, delivered = [], 0
            for m in new:
                ids.append(m.id)
                if m.skip:
                    continue
                st = "ok" if uid in config.ADMIN_IDS else await db.reserve_recv(uid, db.limit_recv())
                try:
                    if st == "ok":
                        await self.on_mail(uid, b, m)
                        delivered += 1
                    elif st == "limit_first" and self.on_notice:
                        await self.on_notice(uid, f"🚫 <b>Daily receive limit reached</b> ({db.limit_recv()} messages). New mails are dropped until 12:00 AM IST.")
                except Exception:  # noqa
                    log.exception("deliver failed")
            sets = {"fails": 0, "last_poll": ts.timestamp(),
                    "next_poll": ts + timedelta(seconds=self.interval(b, bool(new)))}
            if delivered:
                sets["last_msg"] = ts
                await db.inc_stat("recv", delivered)
            await db.update_box(b["_id"], sets, ids)
        except Exception:  # noqa
            log.exception("poll error")
        finally:
            self.inflight.discard(b["_id"])
            self.pending[name] = max(0, self.pending[name] - 1)

    # ---------- admin test ----------
    async def probe_all(self):
        res = {}
        for name, p in self.providers.items():
            if p.needs_key and not p.available():
                res[name] = "no key"
                continue
            try:
                r = await asyncio.wait_for(p.create(self.s), timeout=25)
                await asyncio.wait_for(p.fetch(self.s, {"address": r["address"], "data": r.get("data", {})}, set()), timeout=25)
                self._ok(name)
                res[name] = "ok"
            except Exception as e:  # noqa
                self._fail(name, e)
                res[name] = str(e)[:40] or type(e).__name__
        return res
