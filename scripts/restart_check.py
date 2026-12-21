"""Kill the app mid-conversation and during a TMS outage, restart it, and check nothing is lost.
Runs a local server on a file database against the real sandbox:  python scripts/restart_check.py

1. Customer proposes a slot -> server killed (SIGKILL) -> restarted -> customer says yes -> booked once.
2. TMS unreachable while the customer says yes -> customer told it's in progress, write stays in the outbox
   -> server killed -> restarted with the TMS back -> background job finishes the write, exactly once.
3. A silent customer still gets the one reminder after a restart.
"""
import os
import signal
import subprocess
import sys
import tempfile
import time

import httpx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMS = "https://d2fx6o52qv8n2b.cloudfront.net"
PORT = 18931
APP = f"http://127.0.0.1:{PORT}"
DB = os.path.join(tempfile.mkdtemp(), "restart.db")


def server(tms_url=TMS):
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{DB}", TMS_BASE_URL=tms_url, ENABLE_JOBS="true",
               ENABLE_POLLER="false", ENABLE_EVAL_HOOKS="true", TMS_TIMEOUT_S="2", PUBLIC_URL="")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)], cwd=ROOT, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        try:
            if httpx.get(APP + "/health", timeout=1).status_code == 200:
                return p
        except httpx.HTTPError:
            time.sleep(0.5)
    raise RuntimeError("server did not start")


def kill(p):
    p.send_signal(signal.SIGKILL)
    p.wait()


def tms(method, path, key, **kw):
    for i in range(8):
        r = httpx.request(method, TMS + path, headers={"Authorization": f"Bearer {key}"}, timeout=20, **kw)
        if r.status_code < 500 and r.status_code != 429:
            return r.json()
        time.sleep(float(r.headers.get("Retry-After", 2 ** i)))
    raise RuntimeError(path)


def reattempts(awb, key):
    s = tms("GET", f"/v1/shipments/{awb}", key)
    return s.get("next_attempt"), sum(1 for e in s.get("timeline") or [] if e.get("event") == "REATTEMPT_SCHEDULED")


def start_conv(key):
    ndr = tms("POST", "/v1/sandbox/ndr", key, json={"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en",
                                                   "customer_name": "Restart Test"})
    awb = ndr.get("awb") or ndr["data"]["awb"]
    cid = httpx.post(APP + "/api/eval/conversations", json={"awb": awb, "tms_api_key": key}, timeout=60).json()["conversation_id"]
    return awb, cid


def say(cid, text):
    r = httpx.post(f"{APP}/api/eval/conversations/{cid}/messages", json={"text": text}, timeout=90)
    return [m["text"] for m in r.json()["messages"]]


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail and not cond else ""))
    return cond


def main():
    key = httpx.post(TMS + "/v1/sandbox/tenants", json={"name": "restart"}, timeout=20).json()["api_key"]
    ok = True
    p = server()
    awb1, c1 = start_conv(key)
    say(c1, "tomorrow evening")
    awb2, c2 = start_conv(key)
    awb3, c3 = start_conv(key)
    say(c3, "day after tomorrow morning")
    kill(p)

    # TMS outage while the customer confirms
    p = server(tms_url="http://127.0.0.1:9")
    t = time.monotonic()
    r = say(c3, "yes")
    took = time.monotonic() - t
    ok &= check("TMS down: customer gets a holding reply, not an error", bool(r) and "booked" not in r[0].lower(), r)
    ok &= check("TMS down: reply within the 20 s budget", took < 25, f"{took:.1f}s")
    kill(p)

    p = server()
    r = say(c1, "yes")
    na, n = reattempts(awb1, key)
    ok &= check("killed mid-conversation: resumes and books once", n == 1 and na and na["slot"] == "evening", (r, na, n))

    for _ in range(12):  # jobs loop runs every 20 s
        time.sleep(5)
        na, n = reattempts(awb3, key)
        if n:
            break
    ok &= check("outbox write left pending during the outage is finished after restart, once",
                n == 1 and na and na["slot"] == "morning", (na, n))
    st = httpx.get(f"{APP}/api/eval/conversations/{c3}", timeout=20).json()
    ok &= check("conversation marked done after the deferred write", st["outcome"] == "reattempt_scheduled", st)

    adv = httpx.post(f"{APP}/api/eval/conversations/{c2}/advance", json={"minutes": 31}, timeout=30).json()
    ok &= check("silent customer still gets one reminder after restart", len(adv["messages"]) == 1, adv)
    adv = httpx.post(f"{APP}/api/eval/conversations/{c2}/advance", json={"minutes": 32}, timeout=30).json()
    ok &= check("...and only one", len(adv["messages"]) == 0, adv)
    kill(p)
    print("ALL PASSED" if ok else "SOME CHECKS FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
