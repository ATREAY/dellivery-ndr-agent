"""In-process fake of the Dellivery TMS sandbox (same routes, same rules) with chaos knobs.

Used by the tests and the offline eval harness so they run without network or rate limits:
  fail_rate  - 500 BEFORE applying the request
  lost_rate  - apply the write, THEN return 500 ("loses the response to a write that succeeded")
  rate_limit - enforce N requests/minute per key with 429 + Retry-After
"""
import json
import random
import re
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import httpx

IST = timezone(timedelta(hours=5, minutes=30))


class FakeTMS:
    def __init__(self, fail_rate=0.0, lost_rate=0.0, rate_limit=None, seed=7, today=None):
        self.fail_rate, self.lost_rate, self.rate_limit = fail_rate, lost_rate, rate_limit
        self.rng = random.Random(seed)
        self.retry_after = 1
        self.today = today  # date override (IST)
        self.ndrs: dict[str, dict] = {}
        self.ships: dict[str, dict] = {}
        self.idem: dict[tuple, dict] = {}
        self.calls: list[tuple] = []
        self.window: dict[str, list[float]] = defaultdict(list)
        self.lock = threading.Lock()
        self.seq = 0
        self.prefix = "%04X" % random.Random().randrange(16 ** 4)  # unique AWBs across instances

    # ---- seeding ----
    def add_ndr(self, ndr: dict) -> dict:
        ndr = json.loads(json.dumps(ndr))
        self.ndrs[ndr["awb"]] = {**ndr, "status": "open"}
        self.ships[ndr["awb"]] = {
            "awb": ndr["awb"], "brand": ndr.get("brand"), "status": "NDR", "payment_mode": ndr.get("payment_mode", "COD"),
            "cod_amount": ndr.get("cod_amount"), "address": dict(ndr.get("address") or {}), "next_attempt": None,
            "opted_out": False, "payment_link": None,
            "timeline": [{"at": ndr.get("attempted_at") or _now_iso(), "event": "DELIVERY_FAILED",
                          "detail": ndr.get("reason_code")}],
        }
        return ndr

    def make_ndr(self, reason_code="CUSTOMER_NOT_REACHABLE", language=None, name="Test Customer", brand="Plum",
                 city="Mumbai", pincode="400013") -> dict:
        self.seq += 1
        awb = f"FK{self.prefix}{self.seq:05d}"
        return self.add_ndr({
            "ndr_id": f"NDR{self.prefix}{self.seq:05d}", "awb": awb, "brand": brand, "reason_code": reason_code,
            "courier_remark": "Phone switched off, no answer at door", "attempt_no": 1,
            "attempted_at": _now_iso(), "payment_mode": "COD", "cod_amount": 499,
            "customer": {"name": name, "phone": f"98{self.seq:08d}", "preferred_language": language},
            "address": {"line1": "12, Old Road", "city": city, "pincode": pincode},
            "items": [{"sku": "SKU1", "name": "Kurta", "qty": 1}],
        })

    def count(self, awb: str, event: str) -> int:
        return sum(1 for e in self.ships[awb]["timeline"] if e["event"] == event)

    def writes(self, awb: str | None = None) -> list:
        return [c for c in self.calls if c[0] == "POST" and (awb is None or awb in c[1])]

    # ---- transport ----
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            return self._handle(request)

    def _handle(self, req: httpx.Request) -> httpx.Response:
        key = (req.headers.get("authorization") or "").replace("Bearer ", "")
        if not key:
            return _err(401, "UNAUTHORIZED", "Missing or invalid API key")
        path, method = req.url.path, req.method
        body = json.loads(req.content or b"{}") if req.content else {}
        self.calls.append((method, path, body, req.headers.get("idempotency-key")))
        if self.rate_limit:
            now = time.monotonic()
            w = [t for t in self.window[key] if now - t < 60]
            if len(w) >= self.rate_limit:
                self.window[key] = w
                return httpx.Response(429, json={"error": {"code": "RATE_LIMITED"}}, headers={"Retry-After": str(self.retry_after)})
            w.append(now)
            self.window[key] = w
        if self.rng.random() < self.fail_rate:
            return _err(500, "INTERNAL", "Upstream timeout")

        if method == "GET" and path == "/v1/ndr":
            awb = req.url.params.get("awb")
            if awb:
                items = [self.ndrs[awb]] if awb in self.ndrs else []
                return httpx.Response(200, json={"data": items, "page": 1, "per_page": 1, "total": len(items), "next_page": None})
            status = req.url.params.get("status", "open")
            page, per = int(req.url.params.get("page", 1)), int(req.url.params.get("per_page", 50))
            items = [n for n in self.ndrs.values() if n["status"] == status]
            chunk = items[(page - 1) * per: page * per]
            nxt = page + 1 if page * per < len(items) else None
            return httpx.Response(200, json={"data": chunk, "page": page, "per_page": per, "total": len(items), "next_page": nxt})
        m = re.fullmatch(r"/v1/pincodes/(\w+)", path)
        if m:
            pin = m.group(1)
            valid = bool(re.fullmatch(r"[1-9]\d{5}", pin))
            return httpx.Response(200, json={"pincode": pin, "valid": valid, "serviceable": valid and not pin.startswith("99")})
        m = re.fullmatch(r"/v1/shipments/(\w+)", path)
        if m and method == "GET":
            s = self.ships.get(m.group(1))
            return httpx.Response(200, json=s) if s else _err(404, "NOT_FOUND", "no such shipment")
        m = re.fullmatch(r"/v1/shipments/(\w+)/([\w-]+)", path)
        if m and method == "POST":
            awb, action = m.groups()
            s = self.ships.get(awb)
            if not s:
                return _err(404, "NOT_FOUND", "no such shipment")
            ik = req.headers.get("idempotency-key")
            if ik and (key, ik) in self.idem:
                return httpx.Response(200, json=self.idem[(key, ik)])
            err = self._apply(s, action, body)
            if err:
                return err
            resp = {k: s.get(k) for k in ("awb", "status", "next_attempt", "address", "payment_mode", "payment_link", "opted_out")}
            if ik:
                self.idem[(key, ik)] = resp
            if self.rng.random() < self.lost_rate:
                return _err(500, "INTERNAL", "Upstream timeout")  # applied, but the caller never hears
            return httpx.Response(200, json=resp)
        if method == "POST" and path == "/v1/webhooks":
            return httpx.Response(200, json=body)
        return _err(404, "NOT_FOUND", path)

    def _apply(self, s: dict, action: str, body: dict):
        now = _now_iso()
        if action == "reattempt":
            today = self.today or datetime.now(IST).date()
            try:
                d = datetime.strptime(body.get("date", ""), "%Y-%m-%d").date()
            except ValueError:
                return _err(422, "BAD_DATE", "bad date")
            if d < today or d > today + timedelta(days=3) or d.weekday() == 6:
                return _err(422, "BAD_DATE", f"date must be between {today} and {today + timedelta(days=3)}")
            if body.get("slot") not in ("morning", "afternoon", "evening"):
                return _err(422, "BAD_SLOT", "slot must be morning, afternoon or evening")
            s["status"], s["next_attempt"] = "REATTEMPT_SCHEDULED", {"date": body["date"], "slot": body["slot"]}
            s["timeline"].append({"at": now, "event": "REATTEMPT_SCHEDULED", "detail": f"{body['date']} {body['slot']}"})
        elif action == "address":
            pin = str(body.get("pincode", ""))
            if not re.fullmatch(r"[1-9]\d{5}", pin) or pin.startswith("99"):
                return _err(422, "NOT_SERVICEABLE", "We do not deliver to this pincode")
            s["address"] = {k: body.get(k) for k in ("line1", "landmark", "city", "pincode")}
            s["timeline"].append({"at": now, "event": "ADDRESS_UPDATED", "detail": f"{body.get('line1')}, {pin}"})
        elif action == "payment-mode":
            s["payment_mode"] = "PREPAID_PENDING"
            s["payment_link"] = f"https://pay.dellivery.example/{s['awb']}"
            s["timeline"].append({"at": now, "event": "PAYMENT_LINK_SENT", "detail": s["payment_link"]})
        elif action == "rto":
            s["status"] = "RTO_CONFIRMED"
            s["timeline"].append({"at": now, "event": "RTO_CONFIRMED", "detail": body.get("reason")})
        elif action == "opt-out":
            s["opted_out"] = True
            s["timeline"].append({"at": now, "event": "OPTED_OUT", "detail": ""})
        else:
            return _err(404, "NOT_FOUND", action)
        if s["awb"] in self.ndrs:
            self.ndrs[s["awb"]]["status"] = "closed"
        return None


def _err(code: int, c: str, msg: str) -> httpx.Response:
    return httpx.Response(code, json={"error": {"code": c, "message": msg}})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
