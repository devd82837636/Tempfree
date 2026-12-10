import os

from ..utils import html_to_text, rand_name
from .base import Provider, Msg, req


class Mailsac(Provider):
    """Free API key (small monthly quota). Public inboxes. Off unless MAILSAC_KEY is set."""
    name = "mailsac"
    label = "Mailsac"
    public = True
    key_env = ("MAILSAC_KEY",)
    api = "https://mailsac.com/api"

    def _h(self):
        return {"Mailsac-Key": os.getenv("MAILSAC_KEY", "")}

    async def create(self, http):
        return f"{rand_name(10)}@mailsac.com", {}

    async def fetch(self, http, address, creds, seen):
        lst = await req(http, "GET", f"{self.api}/addresses/{address}/messages", headers=self._h())
        out = []
        for m in lst:
            i = m["_id"]
            if i in seen:
                continue
            body = await req(http, "GET", f"{self.api}/text/{address}/{i}", headers=self._h(), as_text=True)
            frm = (m.get("from") or [{}])[0].get("address", "?")
            out.append(Msg(i, frm, m.get("subject", ""), body, m.get("received", "")))
        return out


class Testmail(Provider):
    """testmail.app free tier. Needs TESTMAIL_KEY + TESTMAIL_NAMESPACE."""
    name = "testmail"
    label = "Testmail.app"
    key_env = ("TESTMAIL_KEY", "TESTMAIL_NAMESPACE")

    async def create(self, http):
        tag = rand_name(10)
        return f"{os.getenv('TESTMAIL_NAMESPACE')}.{tag}@inbox.testmail.app", {"tag": tag}

    async def fetch(self, http, address, creds, seen):
        d = await req(http, "GET", "https://api.testmail.app/api/json", params={
            "apikey": os.getenv("TESTMAIL_KEY"), "namespace": os.getenv("TESTMAIL_NAMESPACE"),
            "tag": creds["tag"], "livequery": "false"})
        return [Msg(str(m["id"]), m.get("from", "?"), m.get("subject", ""),
                    m.get("text") or html_to_text(m.get("html") or ""))
                for m in d.get("emails", []) if str(m["id"]) not in seen]
