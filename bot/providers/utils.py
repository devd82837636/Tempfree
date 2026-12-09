import re
from html.parser import HTMLParser


class _P(HTMLParser):
    BLOCK = {"br", "p", "div", "tr", "li", "h1", "h2", "h3", "h4", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.links, self.skip = [], [], 0

    def handle_starttag(self, t, attrs):
        if t in ("script", "style", "head"):
            self.skip += 1
        if t in self.BLOCK:
            self.out.append("\n")
        if t == "a":
            for k, v in attrs:
                if k == "href" and v and v.startswith("http"):
                    self.links.append(v)

    def handle_endtag(self, t):
        if t in ("script", "style", "head") and self.skip:
            self.skip -= 1
        if t in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, d):
        if not self.skip:
            self.out.append(d)


def html_to_text(h: str):
    p = _P()
    try:
        p.feed(h or "")
    except Exception:
        pass
    t = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.out))
    t = re.sub(r"\n\s*\n+", "\n\n", t).strip()
    return t, p.links


_KW = re.compile(r"(otp|code|verif|passcode|pin\b|password|one[- ]time)", re.I)
_NUM = re.compile(r"(?<![\w.])(\d{4,8}|\d{3}[- ]\d{3})(?![\w.])")


def extract_otps(text: str):
    found = []
    for m in _NUM.finditer(text or ""):
        ctx = text[max(0, m.start() - 60): m.end() + 60]
        if _KW.search(ctx):
            c = re.sub(r"[- ]", "", m.group(1))
            if c not in found:
                found.append(c)
    if not found:
        m = re.search(r"(?<![\w.])(\d{6})(?![\w.])", text or "")
        if m:
            found.append(m.group(1))
    return found[:3]


_LK = re.compile(r"(verify|confirm|activate|token|reset|login|auth|magic|otp|signin|validate)", re.I)


def pick_links(text: str, links):
    allv = list(links or []) + re.findall(r"https?://[^\s<>\"')\]]+", text or "")
    out = []
    for l in allv:
        if _LK.search(l) and l not in out and len(l) < 900:
            out.append(l)
    return out[:3]


def short(s: str, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"
