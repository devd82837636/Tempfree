import os


def _i(key, default):
    try:
        return int(os.getenv(key, default))
    except ValueError:
        return int(default)


BOT_TOKEN = os.getenv("BOT_TOKEN", "")
MONGO_URI = os.getenv("MONGO_URI", "")
MONGO_DB = os.getenv("MONGO_DB", "tempmailbot")
ADMIN_IDS = {
    int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",")
    if x.lstrip("-").isdigit()
}
PORT = _i("PORT", 10000)
TZ = os.getenv("TZ_NAME", "Asia/Kolkata")

DAILY_GEN_LIMIT = _i("DAILY_GEN_LIMIT", 4)      # mails a user can create per day
DAILY_RECV_LIMIT = _i("DAILY_RECV_LIMIT", 15)   # messages a user can receive per day
MAIL_TTL_MIN = _i("MAIL_TTL_MIN", 60)           # mailbox lifetime

# Polling throttle: a mailbox is never polled faster than this (hard floor 20s)
MIN_POLL_SECONDS = max(20, _i("MIN_POLL_SECONDS", 30))
# Minimum gap between ANY two requests to the same provider
PROVIDER_MIN_GAP = float(os.getenv("PROVIDER_MIN_GAP", "2"))
TICK_SECONDS = 5  # DB-only scheduler tick, NOT provider polling

SELF_URL = os.getenv("RENDER_EXTERNAL_URL", "")

# Referral boost: each verified invite = BOOST_DAYS days of higher limits
BOOST_DAYS = _i("BOOST_DAYS", 5)
BOOST_GEN = _i("BOOST_GEN_LIMIT", 100)    # mails/day while boosted
BOOST_RECV = _i("BOOST_RECV_LIMIT", 500)  # received messages/day while boosted
