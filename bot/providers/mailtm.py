from ..utils import html_to_text, rand_name
import random
from .base import NameTaken, Provider, ProviderError, Msg, req


class MailTm(Provider):
    name = "mailtm"
    label = "Mail.tm"
    base = "https://api.mail.tm"
    supports_custom = True

    async def create(self, http, name=None):
        d = await req(http, "GET", f"{self.base}/domains")
        items = d.get("hydra:member", []) if isinstance(d, dict) else d
        doms = [x["domain"] for x in items if x.get("isActive", True)]
        if not doms:
            raise ProviderError("no domains")
        addr = f"{name or rand_name(10)}@{random.choice(doms)}"
        pw = rand_name(16)
        try:
            await req(http, "POST", f"{self.base}/accounts", json={"address": addr, "password": pw})
        except ProviderError as e:
            if name and "422" in str(e):
                raise NameTaken(addr)
            raise
        t = await req(http, "POST", f"{self.base}/token", json={"address": addr, "password": pw})
        return addr, {"token": t["token"]}

    async def fetch(self, http, address, creds, seen):
        h = {"Authorization": "Bearer " + creds["token"]}
        d = await req(http, "GET", f"{self.base}/messages", headers=h)
        items = d.get("hydra:member", []) if isinstance(d, dict) else d
        out = []
        for m in items:
            if m["id"] in seen:
                continue
            full = await req(http, "GET", f"{self.base}/messages/{m['id']}", headers=h)
            body = full.get("text") or html_to_text("".join(full.get("html") or []))
            frm = full.get("from") or {}
            out.append(Msg(m["id"], frm.get("address", "?"), full.get("subject", ""), body, full.get("createdAt", "")))
        return out


class MailGw(MailTm):
    name = "mailgw"
    label = "Mail.gw"
    base = "https://api.mail.gw"
