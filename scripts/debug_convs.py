"""Print the full transcript for chosen conversations: python scripts/debug_convs.py data/x.jsonl ID [ID...]"""
import json, os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/d.db"; os.environ["TMS_RATE_PER_MIN"] = "1000000"
from datetime import datetime
from app import agent
from app.dates import IST
from app.db import SessionLocal, init_db
from app.fake_tms import FakeTMS
from app.tms import TMSClient, tenant_of
init_db(); NOW = datetime(2026, 12, 21, 10, 0, tzinfo=IST); agent.now_fn = lambda: NOW
fake = FakeTMS(today=NOW.date()); agent.client_factory = lambda k: TMSClient(k, transport=fake.transport())
db = SessionLocal(); ids = set(sys.argv[2:])
for line in open(sys.argv[1], encoding="utf-8"):
    c = json.loads(line); cid = c.get("conversation_id") or c.get("id")
    if ids and cid not in ids: continue
    ndr = fake.make_ndr(c["reason_code"], {"en": "en", "hi": "hi", "ta": "ta"}.get(c["language"]))
    ship, _ = agent.upsert_shipment(db, ndr, tenant_of("k")); conv, _ = agent.start_conversation(db, ship, "k", "dbg")
    print(f"== {cid} gold={c['gold']}")
    for t in c["customer_turns"]:
        r = agent.handle_message(db, conv.id, t); print("  C:", t); print("  B:", (r[0] if r else "[]")[:150])
