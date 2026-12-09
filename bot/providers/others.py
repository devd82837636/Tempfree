import random
from urllib.parse import quote

from .. import config
from .base import Provider, ProviderError, Msg, rname, items, pick, fmt_sender


def _msg(m, mid, f=None):
    f = f if isinstance(f, dict) and f else m
    return Msg(str(mid), fmt_sender(pick(m, "from", "from_mail", "f", "sender", "headerfrom")),
               pick(m, "subject", "s", "title"),
               pick(f, "text", "body_text", "text_plain", "body", "intro"),
               pick(f, "html", "body_html", "html_sanitized"))


class MailForSpam(Provider):
    name, label, gap, public = "mailforspam", "MailForSpam", 2.5, True
    base = "https://www.mailforspam.com"
    domains = ["mailforspam.com", "tempmail.io", "disposable.email"]

    async def create(self, s):
        return {"address": f"{rname()}@{random.choice(self.domains)}", "data": {}}

    async def fetch(self, s, box, seen):
        a = quote(box["address"])
        d = await self._r(s, "GET", f"{self.base}/api/mailboxes/{a}/emails")
        out = []
        for m in items(d, "emails", "messages", "data"):
            mid = pick(m, "id", "_id")
            if not mid or str(mid) in seen:
                continue
            f = await self._r(s, "GET", f"{self.base}/api/mailboxes/{a}/emails/{mid}")
            out.append(_msg(m, mid, f))
        return out


class TempMailPlus(Provider):
    name, label, gap, public = "tmplus", "TempMail.plus", 2.0, True
    base = "https://tempmail.plus"
    domains = ["mailto.plus", "fexpost.com", "fexbox.org", "mailbox.in.ua", "rover.info",
               "chitthi.in", "fextemp.com", "any.pink", "merepost.com"]

    async def create(self, s):
        return {"address": f"{rname()}@{random.choice(self.domains)}", "data": {}}

    async def fetch(self, s, box, seen):
        a = box["address"]
        d = await self._r(s, "GET", f"{self.base}/api/mails", params={"email": a, "limit": 20, "epin": ""})
        out = []
        for m in d.get("mail_list", []):
            mid = m.get("mail_id")
            if mid is None or str(mid) in seen:
                continue
            f = await self._r(s, "GET", f"{self.base}/api/mails/{mid}", params={"email": a, "epin": ""})
            out.append(Msg(str(mid), fmt_sender({"name": m.get("from_name"), "address": m.get("from_mail")}),
                           m.get("subject", ""), f.get("text") or "", f.get("html") or ""))
        return out


class Harakiri(Provider):
    name, label, gap, public, experimental = "harakiri", "HarakiriMail", 2.5, True, True
    base = "https://harakirimail.com"

    async def create(self, s):
        n = rname()
        return {"address": f"{n}@harakirimail.com", "data": {"name": n}}

    async def fetch(self, s, box, seen):
        d = await self._r(s, "GET", f"{self.base}/api/v1/inbox/{box['data']['name']}")
        out = []
        for m in items(d, "emails", "messages", "data"):
            mid = pick(m, "id", "_id")
            if not mid or str(mid) in seen:
                continue
            f = await self._r(s, "GET", f"{self.base}/api/v1/email/{mid}")
            out.append(_msg(m, mid, f))
        return out


class Inboxes(Provider):
    name, label, gap, public, experimental = "inboxes", "Inboxes", 2.5, True, True
    base = "https://inboxes.com"
    _domains = None

    async def create(self, s):
        if not self._domains:
            try:
                d = await self._r(s, "GET", f"{self.base}/api/v2/domain")
                self._domains = [x.get("qdn") for x in items(d, "domains") if x.get("qdn")] or ["inboxes.com"]
            except ProviderError:
                self._domains = ["inboxes.com"]
        return {"address": f"{rname()}@{random.choice(self._domains)}", "data": {}}

    async def fetch(self, s, box, seen):
        d = await self._r(s, "GET", f"{self.base}/api/v2/inbox/{quote(box['address'])}")
        out = []
        for m in items(d, "msgs", "messages"):
            mid = pick(m, "uid", "id")
            if not mid or str(mid) in seen:
                continue
            f = await self._r(s, "GET", f"{self.base}/api/v2/message/{mid}")
            out.append(_msg(m, mid, f))
        return out


class Mail123(Provider):
    name, label, gap, public, experimental = "mail123", "Mail123", 2.5, True, True
    base = "https://mail123.fr"

    async def create(self, s):
        d = await self._r(s, "GET", f"{self.base}/api/v1/mailbox/new")
        a = pick(d, "address", "email", "mailbox")
        if not a or "@" not in a:
            raise ProviderError("bad response")
        return {"address": a, "data": {}}

    async def fetch(self, s, box, seen):
        a = quote(box["address"])
        d = await self._r(s, "GET", f"{self.base}/api/v1/mailbox/{a}/messages", params={"limit": 50})
        out = []
        for m in items(d, "messages", "data"):
            mid = pick(m, "id", "_id")
            if not mid or str(mid) in seen:
                continue
            f = m
            if not pick(m, "text", "html"):
                f = await self._r(s, "GET", f"{self.base}/api/v1/mailbox/{a}/messages/{mid}")
            out.append(_msg(m, mid, f))
        return out


class DevMail(Provider):
    name, label, gap, public, experimental = "devmail", "DevMail", 2.5, True, True
    base = "https://devmail.uk"

    async def create(self, s):
        d = await self._r(s, "GET", f"{self.base}/api/new")
        mb = pick(d, "mailbox", "email", "address")
        if not mb:
            raise ProviderError("bad response")
        addr = mb if "@" in mb else pick(d, "email", "address", default=f"{mb}@devmail.uk")
        return {"address": addr, "data": {"mailbox": mb.split("@")[0]}}

    async def fetch(self, s, box, seen):
        d = await self._r(s, "GET", f"{self.base}/api/inbox/{box['data']['mailbox']}", params={"detail": "true"})
        return [_msg(m, pick(m, "id", "_id")) for m in items(d, "messages", "emails", "data")
                if pick(m, "id", "_id") and str(pick(m, "id", "_id")) not in seen]


class Mailsac(Provider):
    name, label, gap, public, needs_key = "mailsac", "Mailsac", 3.0, True, True
    base = "https://mailsac.com/api"

    def available(self):
        return bool(config.MAILSAC_KEY)

    def _h(self):
        return {"Mailsac-Key": config.MAILSAC_KEY}

    async def create(self, s):
        return {"address": f"{rname()}@mailsac.com", "data": {}}

    async def fetch(self, s, box, seen):
        a = box["address"]
        d = await self._r(s, "GET", f"{self.base}/addresses/{a}/messages", headers=self._h())
        out = []
        for m in items(d):
            mid = m.get("_id")
            if not mid or mid in seen:
                continue
            t = await self._r(s, "GET", f"{self.base}/text/{a}/{mid}", expect="text", headers=self._h())
            out.append(Msg(mid, fmt_sender(m.get("from")), m.get("subject", ""), t, ""))
        return out
