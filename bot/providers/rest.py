import random

from ..utils import html_to_text, rand_name
from .base import Provider, ProviderError, Msg, req, mid


class TempMailPlus(Provider):
    name = "tempmailplus"
    label = "TempMail.plus"
    domains = ["mailto.plus", "fexpost.com", "fexbox.org", "mailbox.in.ua", "rover.info",
               "chitthi.in", "fextemp.com", "any.pink", "merepost.com"]

    async def create(self, http):
        return f"{rand_name(10)}@{random.choice(self.domains)}", {}

    async def fetch(self, http, address, creds, seen):
        d = await req(http, "GET", "https://tempmail.plus/api/mails", params={"email": address, "limit": 20, "epin": ""})
        out = []
        for m in d.get("mail_list", []):
            i = str(m["mail_id"])
            if i in seen:
                continue
            f = await req(http, "GET", f"https://tempmail.plus/api/mails/{i}", params={"email": address, "epin": ""})
            body = f.get("text") or html_to_text(f.get("html") or "")
            out.append(Msg(i, m.get("from_mail", "?"), m.get("subject", ""), body, m.get("time", "")))
        return out


class OneSecMail(Provider):
    name = "1secmail"
    label = "1secMail"
    experimental = True  # often blocked from cloud IPs; auto-disables
    api = "https://www.1secmail.com/api/v1/"
    domains = ["1secmail.com", "1secmail.org", "1secmail.net"]

    async def create(self, http):
        return f"{rand_name(10)}@{random.choice(self.domains)}", {}

    async def fetch(self, http, address, creds, seen):
        login, domain = address.split("@")
        lst = await req(http, "GET", self.api, params={"action": "getMessages", "login": login, "domain": domain})
        out = []
        for m in lst:
            i = str(m["id"])
            if i in seen:
                continue
            f = await req(http, "GET", self.api, params={"action": "readMessage", "login": login, "domain": domain, "id": i})
            body = f.get("textBody") or html_to_text(f.get("htmlBody") or f.get("body") or "")
            out.append(Msg(i, m.get("from", "?"), m.get("subject", ""), body, m.get("date", "")))
        return out


class TempMailLol(Provider):
    name = "tempmaillol"
    label = "TempMail.lol"
    api = "https://api.tempmail.lol/v2"

    async def create(self, http):
        d = await req(http, "POST", f"{self.api}/inbox/create", json={})
        return d["address"], {"token": d["token"]}

    async def fetch(self, http, address, creds, seen):
        d = await req(http, "GET", f"{self.api}/inbox", params={"token": creds["token"]})
        if d.get("expired"):
            raise ProviderError("inbox expired")
        out = []
        for m in d.get("emails", []):
            i = mid(m.get("from"), m.get("subject"), m.get("date"))
            if i in seen:
                continue
            body = m.get("body") or html_to_text(m.get("html") or "")
            out.append(Msg(i, m.get("from", "?"), m.get("subject", ""), body, str(m.get("date", ""))))
        return out


class CatchMail(Provider):
    """Best-effort: endpoint shape not verified live. Auto-disables if it fails."""
    name = "catchmail"
    label = "CatchMail.io"
    experimental = True
    api = "https://api.catchmail.io/api/v1"

    async def create(self, http):
        return f"{rand_name(10)}@catchmail.io", {}

    async def fetch(self, http, address, creds, seen):
        d = await req(http, "GET", f"{self.api}/mailbox", params={"address": address})
        items = d if isinstance(d, list) else (d.get("messages") or d.get("data") or [])
        out = []
        for m in items:
            i = str(m.get("id") or m.get("_id") or mid(m.get("from"), m.get("subject"), m.get("date")))
            if i in seen:
                continue
            body = m.get("body") or m.get("text") or ""
            if not body and m.get("id"):
                try:
                    f = await req(http, "GET", f"{self.api}/message/{m['id']}", params={"mailbox": address})
                    body = (f.get("body") or {}).get("text") if isinstance(f.get("body"), dict) else (f.get("body") or f.get("text") or "")
                    if not body:
                        body = html_to_text((f.get("body") or {}).get("html", "") if isinstance(f.get("body"), dict) else f.get("html", ""))
                except Exception:
                    pass
            sender = m.get("from") or m.get("sender") or "?"
            out.append(Msg(i, str(sender), m.get("subject", ""), body or "", str(m.get("date", ""))))
        return out
