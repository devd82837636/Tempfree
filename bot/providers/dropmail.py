from .. import config
from .base import Provider, ProviderError, Msg


class DropMail(Provider):
    name, label, gap = "dropmail", "DropMail", 3.0
    _token = None

    async def _tok(self, s):
        if config.DROPMAIL_TOKEN:
            return config.DROPMAIL_TOKEN
        if not self._token:
            d = await self._r(s, "POST", "https://dropmail.me/api/token/generate",
                              data={"type": "af", "lifetime": "1d"})
            self._token = d.get("token")
            if not self._token:
                raise ProviderError("no token")
        return self._token

    async def _gql(self, s, q, v=None):
        t = await self._tok(s)
        d = await self._r(s, "POST", f"https://dropmail.me/api/graphql/{t}", json={"query": q, "variables": v or {}})
        if d.get("errors"):
            self._token = None
            raise ProviderError(str(d["errors"])[:80])
        return d["data"]

    async def create(self, s):
        d = await self._gql(s, "mutation{introduceSession{id addresses{address}}}")
        ses = d["introduceSession"]
        return {"address": ses["addresses"][0]["address"], "data": {"sid": ses["id"]}}

    async def fetch(self, s, box, seen):
        d = await self._gql(s, "query($id:ID!){session(id:$id){mails{id fromAddr headerSubject text html}}}",
                            {"id": box["data"]["sid"]})
        if not d.get("session"):
            raise ProviderError("session expired")
        return [Msg(m["id"], m.get("fromAddr", ""), m.get("headerSubject", ""), m.get("text") or "", m.get("html") or "")
                for m in d["session"]["mails"] if m["id"] not in seen]
