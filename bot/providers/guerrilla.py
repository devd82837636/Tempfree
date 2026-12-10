from ..utils import html_to_text
from .base import Provider, Msg, req

API = "https://api.guerrillamail.com/ajax.php"


class Guerrilla(Provider):
    name = "guerrilla"
    label = "GuerrillaMail"

    async def create(self, http):
        d = await req(http, "GET", API, params={"f": "get_email_address", "ip": "127.0.0.1", "agent": "tempmailbot"})
        return d["email_addr"], {"sid": d["sid_token"]}

    async def fetch(self, http, address, creds, seen):
        sid = creds["sid"]
        d = await req(http, "GET", API, params={"f": "check_email", "seq": 0, "sid_token": sid})
        out = []
        for m in d.get("list", []):
            mid_ = str(m["mail_id"])
            if mid_ in seen or m.get("mail_from") == "no-reply@guerrillamail.com":
                continue
            full = await req(http, "GET", API, params={"f": "fetch_email", "email_id": mid_, "sid_token": sid})
            out.append(Msg(mid_, m.get("mail_from", "?"), m.get("mail_subject", ""),
                           html_to_text(full.get("mail_body", "")), m.get("mail_date", "")))
        return out
