import os

from ..utils import html_to_text, rand_name
from .base import MailboxGone, Provider, ProviderError, Msg, req


class Dropmail(Provider):
    name = "dropmail"
    label = "DropMail.me"
    experimental = True
    _token = None

    def _tok(self):
        if not self._token:
            # Set DROPMAIL_TOKEN (free, from dropmail.me/api) for stable limits;
            # "web-test-*" tokens work for light testing only.
            self._token = os.getenv("DROPMAIL_TOKEN") or f"web-test-{rand_name(12)}"
        return self._token

    async def _q(self, http, query, variables=None):
        d = await req(http, "POST", f"https://dropmail.me/api/graphql/{self._tok()}",
                      json={"query": query, "variables": variables or {}})
        if d.get("errors"):
            raise ProviderError(str(d["errors"])[:150])
        return d["data"]

    async def create(self, http):
        d = await self._q(http, "mutation{introduceSession{id,expiresAt,addresses{address}}}")
        s = d["introduceSession"]
        return s["addresses"][0]["address"], {"sid": s["id"]}

    async def fetch(self, http, address, creds, seen):
        d = await self._q(http, "query($id:ID!){session(id:$id){mails{id fromAddr headerSubject text}}}",
                          {"id": creds["sid"]})
        if not d.get("session"):
            raise MailboxGone("session expired")
        return [Msg(m["id"], m.get("fromAddr", "?"), m.get("headerSubject", ""), m.get("text") or "")
                for m in d["session"]["mails"] if m["id"] not in seen]


class Maildrop(Provider):
    name = "maildrop"
    label = "Maildrop.cc"
    public = True
    experimental = True
    url = "https://api.maildrop.cc/graphql"

    async def _q(self, http, query, variables):
        d = await req(http, "POST", self.url, json={"query": query, "variables": variables})
        if d.get("errors"):
            raise ProviderError(str(d["errors"])[:150])
        return d["data"]

    async def create(self, http):
        return f"{rand_name(10)}@maildrop.cc", {}

    async def fetch(self, http, address, creds, seen):
        box = address.split("@")[0]
        d = await self._q(http, "query($m:String!){inbox(mailbox:$m){id headerfrom subject date}}", {"m": box})
        out = []
        for m in d.get("inbox") or []:
            if m["id"] in seen:
                continue
            f = await self._q(http, "query($m:String!,$i:String!){message(mailbox:$m,id:$i){data html}}",
                              {"m": box, "i": m["id"]})
            msg = f.get("message") or {}
            body = msg.get("data") or html_to_text(msg.get("html") or "")
            out.append(Msg(m["id"], m.get("headerfrom", "?"), m.get("subject", ""), body, m.get("date", "")))
        return out
