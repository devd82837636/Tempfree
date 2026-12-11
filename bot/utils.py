import html
import re
import secrets
import string


def esc(s):
    return html.escape(s or "", quote=False)


def rand_name(n=10):
    alpha = string.ascii_lowercase + string.digits
    return secrets.choice(string.ascii_lowercase) + "".join(secrets.choice(alpha) for _ in range(n - 1))


def _link(m):
    text = re.sub(r"<[^>]+>", "", m.group(2)).strip()
    return f"{text} ({m.group(1)})" if text else m.group(1)


def html_to_text(s):
    s = s or ""
    s = re.sub(r"(?is)<(script|style).*?</\1>", "", s)
    s = re.sub(r'(?is)<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', _link, s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>|</li>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


_OTP_KEY = re.compile(r"(?i)\b(?:otp|code|pin|passcode|verification|one[- ]time)\b")
# 4-8 digits, ya "123 456" / "123-456". Sentence ke end ka . , allowed hai, 12.50 jaisa decimal nahi
_OTP_NUM = re.compile(r"(?<![\w.,])(\d{3}[ -]\d{3}|\d{4,8})(?!\w|[.,]\d)")
_YEAR = re.compile(r"(?:19|20)\d\d")


def find_otp(text):
    text = re.sub(r"https?://\S+", " ", text or "")  # link ke andar ke number OTP nahi hote
    nums = list(_OTP_NUM.finditer(text))
    keys = [k.span() for k in _OTP_KEY.finditer(text)]
    best = None
    for n in nums:
        for start, end in keys:
            after = n.start() >= end
            dist = n.start() - end if after else start - n.end()
            if not 0 <= dist <= 60:
                continue
            score = dist + (0 if after else 10) + (100 if _YEAR.fullmatch(n.group(1)) else 0)
            if best is None or score < best[0]:
                best = (score, n.group(1))
    if best:
        return re.sub(r"[ -]", "", best[1])
    for n in nums:  # koi keyword nahi: pehla number jo saal na ho (3-3 format skip)
        v = n.group(1)
        if v.isdigit() and not _YEAR.fullmatch(v):
            return v
    return None


def fmt_mail(address, sender, subject, body, otp=None, limit=2500):
    body = (body or "").strip()
    if len(body) > limit:
        body = body[:limit] + "…"
    out = (
        f"📩 <b>New Message</b>\n"
        f"📬 To: <code>{esc(address)}</code>\n"
        f"👤 From: {esc(sender)}\n"
        f"📝 Subject: <b>{esc(subject) or '(no subject)'}</b>\n"
    )
    if otp:
        out += f"🔑 Possible OTP: <code>{otp}</code>\n"
    out += f"\n{esc(body) or '(empty body)'}"
    return out


def ist(dt):
    from datetime import timedelta
    return (dt + timedelta(hours=5, minutes=30)).strftime("%d %b, %I:%M %p IST")


_URL_RE = re.compile(r"https?://[^\s<>()\"']+")
_KEYWORDS = ("verify", "confirm", "activate", "validate", "token", "reset", "magic", "signin", "login", "auth")


def pick_link(text):
    """Best verification-looking link (only keyword links, never random tracking URLs)."""
    for u in _URL_RE.findall(text or ""):
        u = u.rstrip(".,;")
        if len(u) <= 500 and any(k in u.lower() for k in _KEYWORDS):
            return u
    return None
