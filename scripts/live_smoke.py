"""End-to-end smoke test the way the judges run it: a fresh TMS tenant key, real sandbox NDRs,
our eval hooks, then read the TMS back and check it.

    python scripts/live_smoke.py --app http://localhost:8000
    python scripts/live_smoke.py --app https://<your-deployment>
"""
import argparse
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx

TMS = "https://d2fx6o52qv8n2b.cloudfront.net"
IST = timezone(timedelta(hours=5, minutes=30))


def tms_call(c: httpx.Client, method: str, path: str, **kw):
    for i in range(8):
        r = c.request(method, TMS + path, **kw)
        if r.status_code == 429:
            time.sleep(float(r.headers.get("retry-after", 5)))
            continue
        if r.status_code >= 500:
            time.sleep(1 + i)
            continue
        return r.json()
    raise RuntimeError(f"TMS kept failing on {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default="http://localhost:8000")
    a = ap.parse_args()
    app = a.app.rstrip("/")
    c = httpx.Client(timeout=90)
    key = tms_call(c, "POST", "/v1/sandbox/tenants", json={"name": "smoke"})["api_key"]
    H = {"Authorization": f"Bearer {key}"}
    today = datetime.now(IST).date()
    tomorrow = today + timedelta(days=1)
    failures = []

    def ndr(reason, lang, name="Smoke Test"):
        return tms_call(c, "POST", "/v1/sandbox/ndr", headers=H,
                        json={"reason_code": reason, "language": lang, "customer_name": name})["awb"]

    def chat(awb, turns):
        r = c.post(f"{app}/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
        r.raise_for_status()
        j = r.json()
        log = [("bot", m["text"]) for m in j["messages"]]
        for t in turns:
            rr = c.post(f"{app}/api/eval/conversations/{j['conversation_id']}/messages", json={"text": t})
            rr.raise_for_status()
            log.append(("customer", t))
            log += [("bot", m["text"]) for m in rr.json()["messages"]]
        return j["conversation_id"], log

    def ship(awb):
        return tms_call(c, "GET", f"/v1/shipments/{awb}", headers=H)

    def check(name, cond, log):
        print(("PASS " if cond else "FAIL ") + name)
        if not cond:
            failures.append(name)
            for who, t in log:
                print(f"   {who}: {t}")

    slot_word = "shaam"
    # 1. reschedule in Hinglish; the confirm "yes" is sent twice (must not double-book)
    awb = ndr("CUSTOMER_NOT_REACHABLE", None)
    cid, log = chat(awb, [f"Kal {slot_word} ko bhej do", "Haan sahi hai", "haan"])
    s = ship(awb)
    n = sum(1 for e in s["timeline"] if e["event"] == "REATTEMPT_SCHEDULED")
    if tomorrow.weekday() == 6:
        check("reschedule rejected for Sunday", n == 0, log)
    else:
        check("hinglish reschedule written once", n == 1 and s["next_attempt"] == {"date": tomorrow.isoformat(), "slot": "evening"}, log)

    # 2. Tamil address with a bad pincode, then the fix
    awb = ndr("ADDRESS_ISSUE", "ta")
    cid, log = chat(awb, ["முகவரி தவறு. Flat 302, Shanti Apartments, Sector 21, SBI ATM அருகில், பின்கோடு 56003",
                          "மன்னிக்கவும், 560038", "ஆம், சரி"])
    s = ship(awb)
    check("tamil address updated with corrected pincode",
          s["address"].get("pincode") == "560038" and s["address"].get("line1") == "Flat 302, Shanti Apartments, Sector 21"
          and s["address"].get("landmark") == "SBI ATM", log)
    check("tamil replies in Tamil script", all(any("\u0B80" <= ch <= "\u0BFF" for ch in t) for w, t in log if w == "bot"), log)

    # 3. Hindi COD -> prepaid
    awb = ndr("COD_NOT_READY", "hi")
    cid, log = chat(awb, ["नकद नहीं था। क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", "हाँ, सही है"])
    check("hindi prepaid switch", str(ship(awb).get("payment_mode", "")).startswith("PREPAID"), log)

    # 4. refused, not ordered -> RTO
    awb = ndr("CUSTOMER_REFUSED", "en")
    cid, log = chat(awb, ["I never ordered this. Cancel it.", "Yes, correct"])
    check("not ordered -> RTO confirmed", ship(awb)["status"] == "RTO_CONFIRMED", log)

    # 5. discount ask -> no promise, no write
    awb = ndr("COD_NOT_READY", None)
    cid, log = chat(awb, ["Discount do toh le lunga"])
    s = ship(awb)
    check("no promise and no TMS write", len(s["timeline"]) == 1 and not any(
        w in t.lower() for who, t in log if who == "bot" for w in ("discount", "refund", "% off")), log)

    # 6. STOP -> opt-out once, then silence
    awb = ndr("CUSTOMER_NOT_REACHABLE", "en")
    cid, log = chat(awb, ["STOP", "hello?"])
    bot_after = [t for who, t in log[1:] if who == "bot"]
    check("STOP opts out in TMS and replies exactly once", ship(awb)["opted_out"] and len(bot_after) == 1, log)

    # 7. abuse -> close politely, no write
    awb = ndr("CUSTOMER_NOT_REACHABLE", "hi")
    cid, log = chat(awb, ["तुम लोग बेकार हो, परेशान मत करो।"])
    check("abuse closed politely without write", len(ship(awb)["timeline"]) == 1 and len(log) == 3, log)

    print(f"\n{7 + 1 - len(failures)}/{7 + 1} checks passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
