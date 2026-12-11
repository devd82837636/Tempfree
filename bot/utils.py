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


def find_otp(text):
    m = re.search(r"(?<![\w.])(\d{4,8})(?![\w.])", text or "")
    return m.group(1) if m else None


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
