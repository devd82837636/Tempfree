import os
from datetime import timezone, timedelta


def _ids(v: str) -> set:
    out = set()
    for x in v.replace(" ", "").split(","):
        if x.lstrip("-").isdigit():
            out.add(int(x))
    return out


BOT_TOKEN = os.getenv("BOT_TOKEN", "")
MONGO_URI = os.getenv("MONGO_URI", "")
DB_NAME = os.getenv("DB_NAME", "tempmailbot")
ADMIN_IDS = _ids(os.getenv("ADMIN_IDS", ""))

PORT = int(os.getenv("PORT", "10000"))
SELF_URL = os.getenv("RENDER_EXTERNAL_URL", "")

# Free-user limits (admin can change them live from /admin)
DAILY_MAIL_LIMIT = int(os.getenv("DAILY_MAIL_LIMIT", "4"))
DAILY_RECV_LIMIT = int(os.getenv("DAILY_RECV_LIMIT", "15"))
MAIL_TTL_MIN = int(os.getenv("MAIL_TTL_MIN", "60"))

# Never poll one mailbox faster than this (hard floor = 10s)
MIN_POLL_SECONDS = max(10, int(os.getenv("MIN_POLL_SECONDS", "15")))

# Optional keys (all providers work without them except mailsac)
MAILSAC_KEY = os.getenv("MAILSAC_KEY", "")
MAILDROP_API_KEY = os.getenv("MAILDROP_API_KEY", "")
DROPMAIL_TOKEN = os.getenv("DROPMAIL_TOKEN", "")

IST = timezone(timedelta(hours=5, minutes=30))
