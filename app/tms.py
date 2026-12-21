"""Client for the Dellivery TMS: slow, flaky, rate-limited (30/min per key), paginated.

- Rate limiting: a token bucket *per API key* (the eval passes its own key per conversation, so
  nothing is shared or cached across keys). Background polling is low priority: it only spends
  a token when a few are left over for live conversations.
- Retries: 5xx, 429, timeouts and connection errors, with exponential backoff + full jitter,
  honouring Retry-After. 4xx business errors (BAD_DATE, NOT_SERVICEABLE...) are never retried.
- Writes always carry an Idempotency-Key (see writeback.py for the lost-response handling).
"""
import contextvars
import hashlib
import logging
import random
import threading
import time
from collections import Counter
from typing import Any, Iterator

import httpx

from .config import settings

log = logging.getLogger("tms")


# Deadline (time.monotonic) for the current live request. A customer reply must not hang on a
# 51 s Retry-After: past the budget we give up and the outbox worker finishes the write later.
request_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar("request_deadline", default=None)


def remaining_budget() -> float | None:
    d = request_deadline.get()
    return None if d is None else d - time.monotonic()


def tenant_of(api_key: str) -> str:
    return "t_" + hashlib.sha256((api_key or "").encode()).hexdigest()[:10]


class TMSError(Exception):
    def __init__(self, message: str, status: int | None = None, code: str | None = None, body: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.body = body


class TMSBusinessError(TMSError):
    """The TMS understood and rejected the request (4xx). Retrying won't help."""


class TMSUnavailable(TMSError):
    """Gave up after retries (5xx / timeout / 429). For a write the outcome is UNKNOWN."""


class TokenBucket:
    def __init__(self, rate_per_min: float, capacity: int = 5):
        self.rate = rate_per_min / 60.0
        self.capacity = capacity
        self.tokens = float(capacity)
        self.updated = time.monotonic()
        self.blocked_until = 0.0
        self.lock = threading.Lock()

    def _refill(self, now: float) -> None:
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now

    def acquire(self, low_priority: bool = False, timeout: float = 30.0) -> bool:
        need = 3.0 if low_priority else 1.0  # low priority leaves 2 tokens for live chats
        deadline = time.monotonic() + timeout
        while True:
            with self.lock:
                now = time.monotonic()
                self._refill(now)
                if now >= self.blocked_until and self.tokens >= need:
                    self.tokens -= 1.0
                    return True
                wait = max(self.blocked_until - now, (need - self.tokens) / self.rate, 0.05)
            if time.monotonic() + wait > deadline:
                return False
            time.sleep(min(wait, 1.0))

    def penalise(self, retry_after: float) -> None:
        """On a 429: empty the bucket and pause every caller sharing this key."""
        with self.lock:
            self.tokens = 0.0
            self.blocked_until = max(self.blocked_until, time.monotonic() + retry_after)


class Stats:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.c: Counter = Counter()
        self.last_error: str | None = None

    def inc(self, key: str, n: int = 1) -> None:
        with self.lock:
            self.c[key] += n

    def snapshot(self) -> dict:
        with self.lock:
            d = dict(self.c)
        d["last_error"] = self.last_error
        return d


STATS = Stats()
_buckets: dict[str, TokenBucket] = {}
_buckets_lock = threading.Lock()


def bucket_for(api_key: str) -> TokenBucket:
    t = tenant_of(api_key)
    with _buckets_lock:
        if t not in _buckets:
            _buckets[t] = TokenBucket(settings.tms_rate_per_min)
        return _buckets[t]


def _retry_after(resp: httpx.Response) -> float | None:
    v = resp.headers.get("retry-after")
    if not v:
        return None
    try:
        return max(0.0, float(v))
    except ValueError:
        return None


class TMSClient:
    def __init__(self, api_key: str, base_url: str | None = None, transport: httpx.BaseTransport | None = None,
                 max_retries: int | None = None, backoff_base: float = 0.5, sleep=time.sleep):
        if not api_key:
            raise ValueError("TMS api key required")
        self.api_key = api_key
        self.tenant = tenant_of(api_key)
        self.base_url = (base_url or settings.tms_base_url).rstrip("/")
        self.max_retries = settings.tms_max_retries if max_retries is None else max_retries
        self.backoff_base = backoff_base
        self.sleep = sleep
        self.bucket = bucket_for(api_key)
        self.http = httpx.Client(base_url=self.base_url, timeout=settings.tms_timeout_s, transport=transport,
                                 headers={"Authorization": f"Bearer {api_key}"})

    def close(self) -> None:
        self.http.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    # ---- core request loop -------------------------------------------------
    def request(self, method: str, path: str, *, json: Any = None, params: dict | None = None,
                idem_key: str | None = None, low_priority: bool = False) -> Any:
        headers = {"Idempotency-Key": idem_key} if idem_key else {}
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            left = remaining_budget()
            if left is not None and left <= 0:
                STATS.inc("budget_exceeded")
                raise TMSUnavailable("live request time budget exhausted")
            if not self.bucket.acquire(low_priority=low_priority, timeout=30.0 if left is None else min(30.0, left)):
                STATS.inc("rate_limit_wait_timeouts")
                raise TMSUnavailable("local rate limiter timeout")
            STATS.inc("requests")
            STATS.inc(f"{method.lower()}_requests")
            try:
                timeout = settings.tms_timeout_s if left is None else max(1.0, min(settings.tms_timeout_s, left))
                resp = self.http.request(method, path, json=json, params=params, headers=headers, timeout=timeout)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                STATS.inc("timeouts" if isinstance(e, httpx.TimeoutException) else "conn_errors")
                last = TMSUnavailable(f"{type(e).__name__}: {e}")
                self._backoff(attempt, None)
                continue

            if resp.status_code < 400:
                STATS.inc("ok")
                try:
                    return resp.json()
                except ValueError:
                    return {}
            body = _safe_json(resp)
            code = (body.get("error") or {}).get("code") if isinstance(body, dict) else None
            if resp.status_code == 429:
                STATS.inc("http_429")
                ra = _retry_after(resp) or 2.0
                self.bucket.penalise(ra)
                last = TMSUnavailable("rate limited", 429, code, body)
                self._backoff(attempt, ra)
                continue
            if resp.status_code >= 500:
                STATS.inc("http_5xx")
                STATS.last_error = f"{resp.status_code} {code} {method} {path}"
                last = TMSUnavailable(f"TMS {resp.status_code}", resp.status_code, code, body)
                self._backoff(attempt, _retry_after(resp))
                continue
            STATS.inc("http_4xx")
            msg = (body.get("error") or {}).get("message") if isinstance(body, dict) else resp.text
            raise TMSBusinessError(msg or f"TMS {resp.status_code}", resp.status_code, code, body)
        STATS.inc("gave_up")
        assert last is not None
        raise last

    def _backoff(self, attempt: int, retry_after: float | None) -> None:
        if attempt >= self.max_retries:
            return
        STATS.inc("retries")
        if retry_after is not None:
            delay = retry_after
        else:  # full jitter: uniform(0, base * 2^attempt), capped
            delay = random.uniform(0, min(8.0, self.backoff_base * (2 ** attempt))) + 0.1
        left = remaining_budget()
        if left is not None and delay >= left:
            STATS.inc("budget_exceeded")
            raise TMSUnavailable(f"would wait {delay:.0f}s, over the live request budget")
        self.sleep(delay)

    # ---- endpoints ---------------------------------------------------------
    def iter_ndrs(self, status: str = "open", per_page: int = 50, max_pages: int = 200,
                  low_priority: bool = True) -> Iterator[dict]:
        page = 1
        seen = 0
        while page and seen < max_pages:
            data = self.request("GET", "/v1/ndr", params={"status": status, "page": page, "per_page": per_page},
                                low_priority=low_priority)
            for item in data.get("data", []):
                yield item
            seen += 1
            page = data.get("next_page")

    def get_ndr(self, awb: str) -> dict | None:
        data = self.request("GET", "/v1/ndr", params={"awb": awb})
        items = data.get("data") or []
        return items[0] if items else None

    def get_shipment(self, awb: str) -> dict:
        return self.request("GET", f"/v1/shipments/{awb}")

    def pincode(self, pincode: str) -> dict:
        return self.request("GET", f"/v1/pincodes/{pincode}")

    def write(self, action: str, awb: str, payload: dict, idem_key: str) -> dict:
        path = {
            "reattempt": "reattempt", "address": "address", "payment_mode": "payment-mode",
            "rto": "rto", "opt_out": "opt-out",
        }[action]
        return self.request("POST", f"/v1/shipments/{awb}/{path}", json=payload, idem_key=idem_key)

    def register_webhook(self, url: str) -> dict:
        return self.request("POST", "/v1/webhooks", json={"url": url})

    def create_sandbox_ndr(self, reason_code: str, language: str | None, customer_name: str) -> dict:
        return self.request("POST", "/v1/sandbox/ndr",
                            json={"reason_code": reason_code, "language": language, "customer_name": customer_name})


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return {"raw": resp.text[:200]}


_pin_cache: dict[str, dict] = {}


def check_pincode(client: TMSClient, pincode: str) -> dict:
    """Pincode serviceability is global reference data, so caching across keys is safe."""
    if pincode in _pin_cache:
        return _pin_cache[pincode]
    res = client.pincode(pincode)
    _pin_cache[pincode] = res
    return res
