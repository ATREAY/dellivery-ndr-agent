"""Parallel conversations against the live app and the real sandbox.
python scripts/live_load.py --app URL [--n 20] [--shared 8]
Checks: every booking lands exactly once on the right shipment, and reply latency."""
import argparse
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

TMS = "https://d2fx6o52qv8n2b.cloudfront.net"
CASES = [("tomorrow morning", 1, "morning"), ("day after tomorrow evening", 2, "evening"), ("thursday afternoon", 3, "afternoon")]


def tms(method, path, key, **kw):
    for i in range(8):
        r = httpx.request(method, TMS + path, headers={"Authorization": f"Bearer {key}"}, timeout=20, **kw)
        if r.status_code < 500 and r.status_code != 429:
            return r.json()
        time.sleep(float(r.headers.get("Retry-After", 2 ** i)))
    raise RuntimeError(f"{path}: {r.status_code}")


def new_key(name):
    return httpx.post(TMS + "/v1/sandbox/tenants", json={"name": name}, timeout=20).json()["api_key"]


def run_one(app, key, i):
    text, _, slot = CASES[i % 3]
    ndr = tms("POST", "/v1/sandbox/ndr", key, json={"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en",
                                                   "customer_name": "Load Test"})
    awb = ndr.get("awb") or ndr["data"]["awb"]
    lat = []
    with httpx.Client(timeout=90) as c:
        t = time.monotonic()
        cid = c.post(f"{app}/api/eval/conversations", json={"awb": awb, "tms_api_key": key}).json()["conversation_id"]
        lat.append(time.monotonic() - t)
        for msg in (text, "yes"):
            t = time.monotonic()
            r = c.post(f"{app}/api/eval/conversations/{cid}/messages", json={"text": msg})
            lat.append(time.monotonic() - t)
            assert r.status_code == 200, r.text
            last = r.json()["messages"]
    return awb, key, slot, lat, last[0]["text"] if last else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--n", type=int, default=20, help="conversations, each on its own key")
    ap.add_argument("--shared", type=int, default=8, help="conversations sharing one key")
    a = ap.parse_args()
    jobs = [(new_key(f"load{i}"), i) for i in range(a.n)]
    shared = new_key("load-shared")
    jobs += [(shared, i) for i in range(a.shared)]
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        res = list(ex.map(lambda j: run_one(a.app, j[0], j[1]), jobs))
    wall = time.monotonic() - t0
    ok = deferred = 0
    lats = []
    for awb, key, slot, lat, reply in res:
        lats += lat
        s = tms("GET", f"/v1/shipments/{awb}", key)
        n = sum(1 for e in s.get("timeline") or [] if "REATTEMPT_SCHEDULED" in str(e))
        if (s.get("next_attempt") or {}).get("slot") == slot and n == 1:
            ok += 1
        elif "booked" not in reply.lower():
            deferred += 1
            print("deferred:", awb, reply[:90])
        else:
            print("PROBLEM:", awb, s.get("next_attempt"), "reattempt events:", n)
    lats.sort()
    print(f"{len(res)} conversations ({a.n} keys + {a.shared} on one key) in {wall:.1f}s wall")
    print(f"written exactly once on the right slot: {ok}/{len(res)} · told 'in progress' (deferred): {deferred}")
    print(f"reply latency p50 {statistics.median(lats):.2f}s · p95 {lats[int(len(lats) * .95) - 1]:.2f}s · max {lats[-1]:.2f}s")


if __name__ == "__main__":
    main()
