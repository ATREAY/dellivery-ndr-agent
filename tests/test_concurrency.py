"""Many customers at once, and one customer double-tapping: no cross-talk, no duplicate writes, no deadlock."""
from concurrent.futures import ThreadPoolExecutor

from app import agent
from app.db import SessionLocal
from app.tms import tenant_of
from tests.conftest import KEY

DAYS = ["today evening", "tomorrow morning", "day after tomorrow afternoon", "thursday evening"]
EXPECT = [("2026-12-21", "evening"), ("2026-12-22", "morning"), ("2026-12-23", "afternoon"), ("2026-12-24", "evening")]


def _new_conv(fake, key=KEY, reason="CUSTOMER_NOT_REACHABLE"):
    db = SessionLocal()
    try:
        ndr = fake.make_ndr(reason, "en", "Asha Verma", "Plum")
        ship, _ = agent.upsert_shipment(db, ndr, tenant_of(key))
        conv, _ = agent.start_conversation(db, ship, key, "test")
        return conv.id, ndr["awb"]
    finally:
        db.close()


def _say(conv_id, text):
    db = SessionLocal()
    try:
        return agent.handle_message(db, conv_id, text)
    finally:
        db.close()


def test_forty_parallel_conversations_no_cross_talk(fake):
    convs = [_new_conv(fake) for _ in range(40)]

    def run(i):
        cid, awb = convs[i]
        r1 = _say(cid, DAYS[i % 4])
        r2 = _say(cid, "yes")
        return i, awb, r1, r2

    with ThreadPoolExecutor(max_workers=20) as ex:
        results = list(ex.map(run, range(40), timeout=120))
    for i, awb, r1, r2 in results:
        date, slot = EXPECT[i % 4]
        assert fake.ships[awb]["next_attempt"] == {"date": date, "slot": slot}, (i, r1, r2)
        assert fake.count(awb, "REATTEMPT_SCHEDULED") == 1
        assert date[-2:].lstrip("0") in r2[0]  # each customer hears about their own day


def test_one_customer_sends_yes_five_times_at_once(fake):
    cid, awb = _new_conv(fake)
    _say(cid, "tomorrow evening")
    with ThreadPoolExecutor(max_workers=5) as ex:
        replies = list(ex.map(lambda _: _say(cid, "yes"), range(5), timeout=60))
    assert fake.count(awb, "REATTEMPT_SCHEDULED") == 1
    assert sum(1 for r in replies if r and "booked" in r[0]) == 1


def test_two_tenants_in_parallel_stay_separate(fake):
    k2 = "tms_secondtenant99"
    a = [_new_conv(fake, KEY) for _ in range(5)]
    b = [_new_conv(fake, k2) for _ in range(5)]

    def run(c):
        _say(c[0], "tomorrow morning")
        _say(c[0], "yes")

    with ThreadPoolExecutor(max_workers=10) as ex:
        list(ex.map(run, a + b, timeout=60))
    db = SessionLocal()
    try:
        from app.db import Conversation
        tenants = {db.get(Conversation, c[0]).tenant for c in a} | {db.get(Conversation, c[0]).tenant for c in b}
    finally:
        db.close()
    assert tenants == {tenant_of(KEY), tenant_of(k2)}
    assert all(fake.count(c[1], "REATTEMPT_SCHEDULED") == 1 for c in a + b)
