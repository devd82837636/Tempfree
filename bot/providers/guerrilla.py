from .base import Provider, ProviderError, Msg


class Guerrilla(Provider):
    name, label, gap = "guerrilla", "GuerrillaMail", 2.5
    base = "https://api.guerrillamail.com/ajax.php"

    async def create(self, s):
        d = await self._r(s, "GET", self.base, params={"f": "get_email_address", "ip": "127.0.0.1", "agent": "Mozilla"})
        if "email_addr" not in d:
            raise ProviderError("bad response")
        return {"address": d["email_addr"], "data": {"sid": d["sid_token"]}}

    async def fetch(self, s, box, seen):
        sid = box["data"]["sid"]
        d = await self._r(s, "GET", self.base, params={"f": "check_email", "seq": 0, "sid_token": sid})
        out = []
        for m in d.get("list", []):
            mid = str(m["mail_id"])
            if mid in seen:
                continue
            if mid == "1" and "guerrillamail" in str(m.get("mail_from", "")):
                out.append(Msg(mid, skip=True))  # built-in welcome mail
                continue
            f = await self._r(s, "GET", self.base, params={"f": "fetch_email", "email_id": mid, "sid_token": sid})
            out.append(Msg(mid, m.get("mail_from", ""), m.get("mail_subject", ""), "", f.get("mail_body", "")))
        return out
