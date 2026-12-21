import time

import httpx
import pytest

from app.tms import TMSBusinessError, TMSClient, TMSUnavailable, TokenBucket


def client(handler, **kw):
    sleeps = []
    c = TMSClient("tms_k1234567890", transport=httpx.MockTransport(handler), sleep=sleeps.append, **kw)
    return c, sleeps


def test_retries_5xx_then_succeeds():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(500) if len(calls) < 3 else httpx.Response(200, json={"ok": 1})
    c, sleeps = client(h)
    assert c.request("GET", "/x") == {"ok": 1}
    assert len(calls) == 3 and len(sleeps) == 2


def test_honours_retry_after_on_429():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "7"}) if len(calls) == 1 else httpx.Response(200, json={})
    c, sleeps = client(h)
    c.bucket.blocked_until = 0  # don't actually wait in the test
    c.bucket.penalise = lambda ra: None
    c.request("GET", "/x")
    assert sleeps == [7.0]


def test_business_errors_are_not_retried():
    calls = []

    def h(req):
        calls.append(1)
        return httpx.Response(422, json={"error": {"code": "BAD_DATE", "message": "nope"}})
    c, _ = client(h)
    with pytest.raises(TMSBusinessError) as e:
        c.request("POST", "/x", json={})
    assert e.value.code == "BAD_DATE" and len(calls) == 1


def test_gives_up_after_max_retries():
    c, sleeps = client(lambda req: httpx.Response(503), max_retries=3)
    with pytest.raises(TMSUnavailable):
        c.request("GET", "/x")
    assert len(sleeps) == 3


def test_timeouts_are_retried():
    calls = []

    def h(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(200, json={"ok": True})
    c, _ = client(h)
    assert c.request("GET", "/x") == {"ok": True}


def test_idempotency_key_header_sent_on_every_retry():
    keys = []

    def h(req):
        keys.append(req.headers.get("idempotency-key"))
        return httpx.Response(500) if len(keys) < 3 else httpx.Response(200, json={})
    c, _ = client(h)
    c.write("reattempt", "AWB1", {"date": "2026-12-22", "slot": "morning"}, "dlv-abc")
    assert keys == ["dlv-abc"] * 3


def test_pagination_reads_every_page():
    def h(req):
        page = int(req.url.params["page"])
        data = [{"ndr_id": f"N{page}-{i}"} for i in range(2)]
        return httpx.Response(200, json={"data": data, "next_page": page + 1 if page < 3 else None})
    c, _ = client(h)
    ids = [n["ndr_id"] for n in c.iter_ndrs(per_page=2, low_priority=False)]
    assert len(ids) == 6 and ids[-1] == "N3-1"


def test_token_bucket_limits_rate():
    b = TokenBucket(rate_per_min=60, capacity=2)  # 1 per second after a burst of 2
    t0 = time.monotonic()
    for _ in range(3):
        assert b.acquire()
    assert time.monotonic() - t0 >= 0.9


def test_low_priority_leaves_headroom_for_live_chats():
    b = TokenBucket(rate_per_min=0.0001, capacity=5)
    b.tokens = 2.0
    assert b.acquire(low_priority=True, timeout=0.05) is False  # poller backs off
    assert b.acquire(low_priority=False, timeout=0.05) is True  # live conversation still served


def test_buckets_are_per_key():
    a = TMSClient("tms_keyA_1234567", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    b = TMSClient("tms_keyB_1234567", transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    assert a.bucket is not b.bucket
    assert a.http.headers["authorization"] != b.http.headers["authorization"]


def test_long_retry_after_inside_live_request_fails_fast():
    """A 429 asking us to wait 51 s must not hold a synchronous customer reply hostage."""
    from app.tms import request_deadline

    def h(req):
        return httpx.Response(429, headers={"Retry-After": "51"})
    c, sleeps = client(h)
    c.bucket.penalise = lambda ra: None
    token = request_deadline.set(time.monotonic() + 20)
    try:
        with pytest.raises(TMSUnavailable):
            c.request("POST", "/x", json={})
    finally:
        request_deadline.reset(token)
    assert sleeps == []  # gave up instead of sleeping past the budget
