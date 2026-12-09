import asyncio
import random
import string
import time
from dataclasses import dataclass

import aiohttp

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


class ProviderError(Exception):
    pass


class RateLimited(ProviderError):
    def __init__(self, retry_after=60):
        super().__init__(f"rate limited ({retry_after}s)")
        self.retry_after = retry_after


@dataclass
class Msg:
    id: str
    sender: str = ""
    subject: str = ""
    text: str = ""
    html: str = ""
    skip: bool = False  # mark as seen but never deliver


class Gate:
    """Per-provider request spacing. Every HTTP call of a provider passes through here."""

    def __init__(self, gap: float):
        self.gap = gap
        self._lock = asyncio.Lock()
        self._last = 0.0
        self._blocked = 0.0

    def block(self, seconds: float):
        self._blocked = max(self._blocked, time.monotonic() + seconds)

    def blocked(self) -> bool:
        return self._blocked > time.monotonic()

    async def wait(self):
        async with self._lock:
            now = time.monotonic()
            delay = max(self._last + self.gap - now, self._blocked - now, 0)
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


async def req(s, method, url, *, expect="json", timeout=15, headers=None, **kw):
    h = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
    h.update(headers or {})
    try:
        async with s.request(method, url, headers=h, timeout=aiohttp.ClientTimeout(total=timeout), **kw) as r:
            if r.status == 429:
                try:
                    ra = int(r.headers.get("Retry-After", "60"))
                except ValueError:
                    ra = 60
                raise RateLimited(ra)
            if r.status >= 400:
                raise ProviderError(f"HTTP {r.status}")
            return await (r.json(content_type=None) if expect == "json" else r.text())
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        raise ProviderError(str(e) or type(e).__name__)


def rname(n=10):
    return random.choice(string.ascii_lowercase) + "".join(
        random.choices(string.ascii_lowercase + string.digits, k=n - 1))


def items(d, *keys):
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for k in keys:
            if isinstance(d.get(k), list):
                return d[k]
    return []


def pick(d, *keys, default=""):
    if not isinstance(d, dict):
        return default
    for k in keys:
        v = d.get(k)
        if v:
            return v
    return default


def fmt_sender(v):
    if isinstance(v, list):
        v = v[0] if v else ""
    if isinstance(v, dict):
        n = v.get("name") or ""
        a = v.get("address") or v.get("email") or ""
        return f"{n} <{a}>" if n and a else (a or n)
    return str(v or "")


class Provider:
    name = "base"
    label = "Base"
    gap = 2.0
    gate_key = None      # providers on the same server share one gate
    public = False       # anyone who guesses the address can read it
    experimental = False
    needs_key = False

    def __init__(self):
        self.gate = Gate(self.gap)

    def available(self) -> bool:
        return True

    async def _r(self, s, method, url, **kw):
        await self.gate.wait()
        try:
            return await req(s, method, url, **kw)
        except RateLimited as e:
            self.gate.block(min(e.retry_after, 600))
            raise

    async def create(self, s) -> dict:  # -> {"address": str, "data": dict}
        raise NotImplementedError

    async def fetch(self, s, box, seen) -> list:  # -> [Msg] only NEW ones, with bodies
        raise NotImplementedError

    async def delete(self, s, box):
        return
