import hashlib
import os
from dataclasses import dataclass

import aiohttp

_TIMEOUT = aiohttp.ClientTimeout(total=15)


@dataclass
class Msg:
    id: str
    sender: str
    subject: str
    body: str
    date: str = ""


class ProviderError(Exception):
    pass


class NameTaken(ProviderError):
    """Custom address name already used."""


class MailboxGone(ProviderError):
    """Sirf ye ek inbox expire hua, provider theek hai."""


def pick(d, *keys):
    """Tolerant list extraction: API may return a bare list or {key: [...]}."""
    if isinstance(d, list):
        return d
    for k in keys:
        if isinstance(d, dict) and isinstance(d.get(k), list):
            return d[k]
    return []


async def req(http, method, url, *, as_text=False, **kw):
    async with http.request(method, url, timeout=_TIMEOUT, **kw) as r:
        if r.status >= 400:
            raise ProviderError(f"HTTP {r.status} {url.split('?')[0]}")
        if as_text:
            return await r.text()
        try:
            return await r.json(content_type=None)
        except Exception:
            raise ProviderError(f"bad json from {url.split('?')[0]}")


def mid(*parts):
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:16]


class Provider:
    name = ""
    label = ""
    public = False        # True = anyone can read this inbox
    key_env = ()          # env vars needed (free keys). Provider stays off if missing
    experimental = False  # endpoint not verified live; auto-disables on failures
    supports_custom = False  # can create address with user-chosen name

    def available(self):
        return all(os.getenv(k) for k in self.key_env)

    async def create(self, http):
        """Return (address, creds_dict)."""
        raise NotImplementedError

    async def fetch(self, http, address, creds, seen):
        """Return list[Msg] for messages whose id is NOT in `seen`."""
        raise NotImplementedError
