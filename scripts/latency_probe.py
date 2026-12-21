"""Reply latency of the synchronous eval path under TMS chaos, 429s and outages (real sleeps).
    python scripts/latency_probe.py"""
import os, sys, tempfile, time, statistics
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/lat.db"
os.environ["ENABLE_JOBS"] = "false"
from app import agent  # noqa
from app.db import SessionLocal, init_db  # noqa
from app.fake_tms import FakeTMS  # noqa
from app.tms import TMSClient, tenant_of  # noqa


def run(label, fake, n=20, rate=25):
    os.environ["TMS_RATE_PER_MIN"] = str(rate)
    import app.tms as t
    t._buckets.clear(); t.settings.tms_rate_per_min = rate
    agent.client_factory = lambda k: TMSClient(k, transport=fake.transport())
    db = SessionLocal(); times = []; outcomes = {}
    for i in range(n):
        key = f"tms_lat_{label}_{i}"  # fresh key per conversation, like separate judge tests
        ndr = fake.make_ndr()
        ship, _ = agent.upsert_shipment(db, ndr, tenant_of(key))
        conv, _ = agent.start_conversation(db, ship, key, "probe")
        agent.handle_message(db, conv.id, "kal shaam ko bhej do")
        t0 = time.monotonic()
        r = agent.handle_message(db, conv.id, "haan")
        times.append(time.monotonic() - t0)
        k = "booked" if "Ho gaya" in r[0] else "deferred" if "confirm ho raha" in r[0] else "other"
        outcomes[k] = outcomes.get(k, 0) + 1
    times.sort()
    print(f"{label:28s} p50={statistics.median(times):5.2f}s p95={times[int(.95*len(times))-1]:5.2f}s "
          f"max={times[-1]:5.2f}s  {outcomes}")


init_db()
run("clean", FakeTMS())
run("chaos 30% 500 + 20% lost", FakeTMS(fail_rate=0.3, lost_rate=0.2, seed=1))
f = FakeTMS(rate_limit=1); f.retry_after = 51
run("TMS 429 Retry-After 51", f, n=5)
run("TMS fully down", FakeTMS(fail_rate=1.0), n=5)
