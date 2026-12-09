"""Run: python -m tests.test_core   (stubs third-party libs, tests logic only)"""
import asyncio, sys, time
from unittest.mock import MagicMock
for m in ("aiohttp", "motor", "motor.motor_asyncio", "pymongo"):
    sys.modules.setdefault(m, MagicMock())

from bot.utils import extract_otps, html_to_text, pick_links
from bot import manager as mgm, db
from bot.providers.base import Provider, Gate


def test_utils():
    assert extract_otps("Your verification code is 482913") == ["482913"]
    assert extract_otps("OTP: 123-456 valid 10 min") == ["123456"]
    t, links = html_to_text('<p>Hi</p><script>x</script><a href="https://a.com/verify?t=1">go</a>')
    assert "Hi" in t and "x" not in t
    assert pick_links(t, links) == ["https://a.com/verify?t=1"]


class Fake(Provider):
    def __init__(self, n): self.name = n; self.label = n; self.gate = Gate(0)
    async def create(self, s): return {"address": f"x@{self.name}", "data": {}}


async def test_round_robin():
    inserted = []
    async def ins(d): d["_id"] = len(inserted); inserted.append(d); return d
    async def noop(*a, **k): return []
    db.insert_box, db.deactivate_user_boxes, db.set_setting, db.inc_stat = ins, noop, noop, noop
    db.setting = lambda k, d=None: d
    mg = mgm.Manager.__new__(mgm.Manager)
    mg.s = None; mg.providers = {n: Fake(n) for n in "abcd"}; mg.order = list("abcd"); mg.rr = 0
    mg.disabled = {"c"}; mg.health = {n: {"fails": 0, "until": 0.0, "err": ""} for n in "abcd"}
    got = [(await mg.create_mailbox(1))["provider"] for _ in range(6)]
    assert got == ["a", "b", "d", "a", "b", "d"], got  # strict rotation, disabled one skipped


def test_interval():
    from datetime import timedelta
    mg = mgm.Manager.__new__(mgm.Manager)
    now = db.now()
    young = {"created": now}; old = {"created": now - timedelta(hours=1)}
    assert all(15 <= mg.interval(young) for _ in range(50))
    assert all(mg.interval(old) >= 100 for _ in range(50))


async def test_gate():
    g = Gate(0.2); t = time.monotonic()
    for _ in range(3): await g.wait()
    assert time.monotonic() - t >= 0.39


if __name__ == "__main__":
    test_utils(); test_interval()
    asyncio.run(test_round_robin()); asyncio.run(test_gate())
    print("ALL OK")
