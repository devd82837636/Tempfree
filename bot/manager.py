"""Provider rotation + throttled polling.

Throttle layers (so small-quota providers don't die):
  1. Per-mailbox: never polled faster than MIN_POLL_SECONDS (>=20s), and the
     interval grows with mailbox age (30s -> 60s -> 120s).
  2. Per-provider: at least PROVIDER_MIN_GAP seconds between ANY two requests.
  3. Circuit breaker: 3 consecutive failures -> provider paused for 10 min.
  4. next_poll is written BEFORE the request, so crashes never cause hammering.

Providers are polled in parallel (one worker per provider), so a slow provider
only delays its own mailboxes.
"""
import asyncio
import logging
import time
from collections import defaultdict
from datetime import timedelta

from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

try:
    from aiogram.types import CopyTextButton
except ImportError:  # very old aiogram
    CopyTextButton = None

from . import config, db, providers
from .providers.base import MailboxGone, NameTaken
from .utils import find_otp, fmt_mail, pick_link

log = logging.getLogger(__name__)


class Throttle:
    def __init__(self, gap):
        self.gap = gap
        self.last = {}
        self.locks = defaultdict(asyncio.Lock)

    async def wait(self, key):
        async with self.locks[key]:
            delay = self.last.get(key, 0) + self.gap - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self.last[key] = time.monotonic()


def copy_button(text, label):
    if CopyTextButton is None:
        return None
    return InlineKeyboardButton(text=label, copy_text=CopyTextButton(text=text))


def mail_keyboard(otp, link):
    rows = []
    if otp and copy_button(otp, ""):
        rows.append([copy_button(otp, f"📋 Copy OTP {otp}")])
    if link:
        rows.append([InlineKeyboardButton(text="🔗 Open verification link", url=link)])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def interval_for_age(age_s):
    base = 30 if age_s < 300 else 60 if age_s < 1800 else 120
    return max(base, config.MIN_POLL_SECONDS)


class Manager:
    def __init__(self, bot, http):
        self.bot, self.http = bot, http
        self.rr = 0
        self.throttle = Throttle(config.PROVIDER_MIN_GAP)
        self.state = {p.name: {"fails": 0, "until": 0.0, "ok": 0, "pauses": 0} for p in providers.ALL}
        self.workers = {}    # provider name -> running task
        self.polling = set()  # mailbox ids being polled right now
        self.user_locks = defaultdict(asyncio.Lock)

    # ---------- provider health ----------
    def cooling(self, p):
        return self.state[p.name]["until"] > time.monotonic()

    def usable(self, p):
        return p.available() and p.name not in db.S().get("disabled", []) and not self.cooling(p)

    def _fail(self, p, e):
        st = self.state[p.name]
        st["fails"] += 1
        log.warning("provider %s failed (%s/3): %s", p.name, st["fails"], e)
        if st["fails"] >= 3:
            # exponential backoff: 10 min, 20, 40 ... max 6 h (reset on first success)
            st["pauses"] += 1
            wait = min(600 * 2 ** (st["pauses"] - 1), 21600)
            st["until"] = time.monotonic() + wait
            st["fails"] = 0
            log.error("provider %s paused for %s min", p.name, wait // 60)

    def _ok(self, p):
        self.state[p.name]["fails"] = 0
        self.state[p.name]["pauses"] = 0
        self.state[p.name]["ok"] += 1

    def reset_health(self):
        for st in self.state.values():
            st.update(fails=0, until=0.0, pauses=0)

    # ---------- create (round-robin) ----------
    async def create_mailbox(self, user_id, name=None):
        n = len(providers.ALL)
        for i in range(n):
            p = providers.ALL[(self.rr + i) % n]
            if not self.usable(p) or (name and not p.supports_custom):
                continue
            try:
                await self.throttle.wait(p.name)
                coro = p.create(self.http, name) if name else p.create(self.http)
                address, creds = await asyncio.wait_for(coro, 12)
            except NameTaken:
                raise
            except Exception as e:
                self._fail(p, e)
                continue
            self._ok(p)
            self.rr = (self.rr + i + 1) % n  # next user starts from the NEXT provider
            return await db.add_mailbox(user_id, p.name, address, creds, config.MIN_POLL_SECONDS)
        return None

    # ---------- polling loop ----------
    async def run(self):
        log.info("poll scheduler started")
        try:
            while True:
                try:
                    await self.tick()
                except Exception:
                    log.exception("tick failed")
                await asyncio.sleep(config.TICK_SECONDS)
        finally:
            for t in self.workers.values():
                t.cancel()

    async def tick(self):
        """Start one worker per provider that has due mailboxes and is not already busy."""
        self.workers = {k: t for k, t in self.workers.items() if not t.done()}
        batches = defaultdict(list)
        for mb in await db.due_mailboxes(200, list(self.workers)):
            if len(batches[mb["provider"]]) < 10:
                batches[mb["provider"]].append(mb)
        for name, batch in batches.items():
            self.workers[name] = asyncio.create_task(self._work(batch))

    async def _work(self, batch):
        for mb in batch:
            try:
                await self.poll(mb)
            except Exception:
                log.exception("poll failed for %s", mb.get("address"))

    async def poll(self, mb):
        key = mb["_id"]
        if key in self.polling:  # /refresh aur scheduler ek saath: duplicate mail mat bhejo
            return
        self.polling.add(key)
        try:
            fresh = await db.get_mailbox(key)  # queue me rehte hue delete/seen badal sakta hai
            if fresh and fresh.get("active"):
                await self._poll(fresh)
        finally:
            self.polling.discard(key)

    async def _poll(self, mb):
        now = db.utcnow()
        if now >= mb["expires_at"]:
            await db.deactivate(mb["_id"])
            try:
                await self.bot.send_message(mb["user_id"], f"⌛ Mail expire ho gaya: <code>{mb['address']}</code>")
            except Exception:
                pass
            return
        p = providers.BY_NAME.get(mb["provider"])
        age = (now - mb["created_at"]).total_seconds()
        await db.set_next_poll(mb["_id"], now + timedelta(seconds=interval_for_age(age)))
        if p is None or self.cooling(p):
            return
        try:
            await self.throttle.wait(p.name)
            msgs = await asyncio.wait_for(
                p.fetch(self.http, mb["address"], mb.get("creds", {}), set(mb.get("seen", []))), 45)
        except MailboxGone:
            await db.deactivate(mb["_id"])
            try:
                await self.bot.send_message(
                    mb["user_id"], f"⌛ Mail provider ki taraf se expire ho gaya: <code>{mb['address']}</code>\nNaya mail bana lo.")
            except Exception:
                pass
            return
        except Exception as e:
            self._fail(p, e)
            return
        self._ok(p)
        for m in msgs:
            await self.deliver(mb, m)

    async def force_poll(self, mb):
        """User pressed /refresh. Still honours the per-mailbox floor."""
        last = mb.get("last_poll") or mb["created_at"]
        if (db.utcnow() - last).total_seconds() < config.MIN_POLL_SECONDS:
            return False
        await self.poll(mb)
        return True

    async def deliver(self, mb, m):
        async with self.user_locks[mb["user_id"]]:  # receive limit sahi gine
            await self._deliver(mb, m)

    async def _deliver(self, mb, m):
        uid = mb["user_id"]
        await db.add_seen(mb["_id"], m.id)
        _, rl = await db.limits_for(uid)
        if rl is not None and await db.used(uid, "recv") >= rl:
            if not await db.recv_notified(uid):
                await db.set_recv_notified(uid)
                try:
                    await self.bot.send_message(
                        uid, f"🚫 Aaj ki receive limit ({rl} messages) khatam. Kal reset hogi.\n🎁 Limit badhane ke liye /invite use karo.")
                except Exception:
                    pass
            return
        await db.bump(uid, "recv")
        await db.store_message(uid, mb["address"], m.sender, m.subject, m.body)
        otp = find_otp(f"{m.subject} {m.body}")
        text = fmt_mail(mb["address"], m.sender, m.subject, m.body, otp)
        kb = mail_keyboard(otp, pick_link(m.body))
        try:
            try:
                await self.bot.send_message(uid, text, disable_web_page_preview=True, reply_markup=kb)
            except TelegramForbiddenError:
                raise
            except Exception:
                if kb is None:
                    raise
                await self.bot.send_message(uid, text, disable_web_page_preview=True)  # retry w/o buttons
        except TelegramForbiddenError:
            await db.deactivate_user(uid)
        except Exception as e:
            log.warning("send failed to %s: %s", uid, e)
