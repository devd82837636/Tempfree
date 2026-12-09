import random

from .base import Provider, Msg, rname, items, pick, fmt_sender


class CatchMail(Provider):
    name, label, gap = "catchmail", "CatchMail", 1.3   # anonymous limit: 1 req/s per IP
    gate_key = "catchmail"
    base = "https://api.catchmail.io"
    domains = ["catchmail.io"]

    async def create(self, s):
        return {"address": f"{rname()}@{random.choice(self.domains)}", "data": {}}

    async def fetch(self, s, box, seen):
        a = box["address"]
        d = await self._r(s, "GET", f"{self.base}/api/v1/mailbox", params={"address": a})
        out = []
        for m in items(d, "messages"):
            if m.get("id") in seen:
                continue
            f = await self._r(s, "GET", f"{self.base}/api/v1/message/{m['id']}", params={"mailbox": a})
            body = f.get("body") or {}
            out.append(Msg(m["id"], fmt_sender(m.get("from")), m.get("subject", ""),
                           body.get("text") or "", body.get("html") or ""))
        return out


class Mailistry(CatchMail):
    name, label, domains = "mailistry", "Mailistry", ["mailistry.com"]


class Zeppost(CatchMail):
    name, label, domains = "zeppost", "Zeppost", ["zeppost.com"]


class GrabMail(CatchMail):
    name, label = "grabmail", "GrabMail"
    gate_key = "grabmail"
    experimental = True
    base = "https://api.grabmail.io"
    domains = ["grabmail.io", "mixozia.com", "linqmail.com"]
