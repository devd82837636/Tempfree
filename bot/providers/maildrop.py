from .. import config
from .base import Provider, Msg, rname


class Maildrop(Provider):
    name, label, gap, public = "maildrop", "Maildrop", 3.0, True
    url = "https://api.maildrop.cc/graphql"

    async def _gql(self, s, q, v):
        h = {"x-api-key": config.MAILDROP_API_KEY} if config.MAILDROP_API_KEY else {}
        d = await self._r(s, "POST", self.url, json={"query": q, "variables": v}, headers=h)
        return d.get("data") or {}

    async def create(self, s):
        n = rname()
        return {"address": f"{n}@maildrop.cc", "data": {"mailbox": n}}

    async def fetch(self, s, box, seen):
        mb = box["data"]["mailbox"]
        d = await self._gql(s, "query($m:String!){inbox(mailbox:$m){id subject headerfrom}}", {"m": mb})
        out = []
        for m in d.get("inbox") or []:
            if m["id"] in seen:
                continue
            f = (await self._gql(s, "query($m:String!,$i:String!){message(mailbox:$m,id:$i){data html}}",
                                 {"m": mb, "i": m["id"]})).get("message") or {}
            out.append(Msg(m["id"], m.get("headerfrom", ""), m.get("subject", ""), f.get("data") or "", f.get("html") or ""))
        return out
