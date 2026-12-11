"""Extra free providers (no API key). Endpoint shapes taken from public SDK docs; all marked
experimental -> the circuit breaker pauses them automatically if they stop working."""
import random

from ..utils import html_to_text, rand_name
from .base import Provider, Msg, pick, req


class TempMailIo(Provider):
    name = "tempmailio"
    label = "Temp-Mail.io"
    experimental = True
    api = "https://api.internal.temp-mail.io/api/v3"
    H = {"Application-Name": "web", "Application-Version": "4.0.0", "Accept": "application/json",
         "Origin": "https://temp-mail.io", "Referer": "https://temp-mail.io/"}

    async def create(self, http):
        d = await req(http, "POST", f"{self.api}/email/new", headers=self.H,
                      json={"min_name_length": 10, "max_name_length": 10})
        return d["email"], {}

    async def fetch(self, http, address, creds, seen):
        lst = await req(http, "GET", f"{self.api}/email/{address}/messages", headers=self.H)
        out = []
        for m in pick(lst, "messages"):
            i = str(m.get("id"))
            if i in seen:
                continue
            body = m.get("body_text") or html_to_text(m.get("body_html") or "")
            out.append(Msg(i, str(m.get("from", "?")), m.get("subject", ""), body, str(m.get("created_at", ""))))
        return out


class Inboxes(Provider):
    name = "inboxes"
    label = "Inboxes.com"
    public = True
    experimental = True
    api = "https://inboxes.com/api/v2"

    async def create(self, http):
        dom = "inboxes.com"
        try:
            d = await req(http, "GET", f"{self.api}/domain")
            doms = [x if isinstance(x, str) else (x.get("qdn") or x.get("domain")) for x in pick(d, "domains")]
            doms = [x for x in doms if x]
            if doms:
                dom = random.choice(doms)
        except Exception:
            pass
        return f"{rand_name(10)}@{dom}", {}

    async def fetch(self, http, address, creds, seen):
        d = await req(http, "GET", f"{self.api}/inbox/{address}")
        out = []
        for m in pick(d, "msgs", "messages"):
            i = str(m.get("uid") or m.get("id"))
            if i in seen:
                continue
            f = await req(http, "GET", f"{self.api}/message/{i}")
            body = f.get("text") or html_to_text(f.get("html") or "")
            out.append(Msg(i, str(m.get("f") or m.get("from") or "?"), m.get("s") or m.get("subject") or "", body))
        return out


class Harakiri(Provider):
    name = "harakiri"
    label = "HarakiriMail"
    public = True
    experimental = True
    api = "https://harakirimail.com/api/v1"

    async def create(self, http):
        return f"{rand_name(10)}@harakirimail.com", {}

    async def fetch(self, http, address, creds, seen):
        d = await req(http, "GET", f"{self.api}/inbox/{address.split('@')[0]}")
        out = []
        for m in pick(d, "emails", "messages", "data"):
            i = str(m.get("id") or m.get("_id"))
            if i in seen:
                continue
            f = await req(http, "GET", f"{self.api}/email/{i}")
            body = f.get("text") or f.get("body_text") or html_to_text(f.get("html") or f.get("body_html") or f.get("body") or "")
            out.append(Msg(i, str(m.get("from", "?")), m.get("subject", ""), body))
        return out


class MailForSpam(Provider):
    name = "mailforspam"
    label = "MailForSpam"
    public = True
    experimental = True
    api = "https://www.mailforspam.com/api/mailboxes"
    domains = ["mailforspam.com", "tempmail.io", "disposable.email"]

    async def create(self, http):
        return f"{rand_name(10)}@{random.choice(self.domains)}", {}

    async def fetch(self, http, address, creds, seen):
        d = await req(http, "GET", f"{self.api}/{address}/emails")
        out = []
        for m in pick(d, "emails", "messages", "data"):
            i = str(m.get("id") or m.get("_id"))
            if i in seen:
                continue
            f = await req(http, "GET", f"{self.api}/{address}/emails/{i}")
            body = f.get("body_text") or html_to_text(f.get("body_html") or "")
            out.append(Msg(i, str(m.get("from", "?")), m.get("subject", ""), body))
        return out
