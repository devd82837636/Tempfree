import random

from .base import Provider, ProviderError, Msg, rname, fmt_sender


class MailTm(Provider):
    name, label, gap = "mailtm", "Mail.tm", 1.8
    base = "https://api.mail.tm"

    async def create(self, s):
        d = await self._r(s, "GET", f"{self.base}/domains")
        doms = [x["domain"] for x in d.get("hydra:member", []) if x.get("isActive", True)]
        if not doms:
            raise ProviderError("no domains")
        addr, pw = f"{rname()}@{random.choice(doms)}", rname(14)
        acc = await self._r(s, "POST", f"{self.base}/accounts", json={"address": addr, "password": pw})
        tok = await self._r(s, "POST", f"{self.base}/token", json={"address": addr, "password": pw})
        return {"address": addr, "data": {"id": acc.get("id"), "token": tok["token"]}}

    async def fetch(self, s, box, seen):
        h = {"Authorization": "Bearer " + box["data"]["token"]}
        d = await self._r(s, "GET", f"{self.base}/messages", headers=h)
        out = []
        for m in d.get("hydra:member", []):
            if m["id"] in seen:
                continue
            f = await self._r(s, "GET", f"{self.base}/messages/{m['id']}", headers=h)
            out.append(Msg(m["id"], fmt_sender(f.get("from")), f.get("subject", ""),
                           f.get("text") or "", "".join(f.get("html") or [])))
        return out

    async def delete(self, s, box):
        d = box.get("data", {})
        if d.get("id"):
            await self._r(s, "DELETE", f"{self.base}/accounts/{d['id']}", expect="text",
                          headers={"Authorization": "Bearer " + d["token"]})


class MailGw(MailTm):
    name, label = "mailgw", "Mail.gw"
    base = "https://api.mail.gw"
