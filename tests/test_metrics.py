"""Console metrics match a hand count for a known set of conversations."""
from fastapi.testclient import TestClient

from app.main import app

SCRIPT = [
    ("CUSTOMER_NOT_REACHABLE", ["tomorrow morning", "yes"]),                       # rescued
    ("FUTURE_DELIVERY_REQUESTED", ["thursday evening", "yes"]),                    # rescued
    ("ADDRESS_ISSUE", ["Flat 4, MG Road, Andheri, Mumbai 400053, near Big Bazaar", "yes"]),  # rescued
    ("COD_NOT_READY", ["can I pay online?", "yes"]),                               # rescued
    ("CUSTOMER_REFUSED", ["I don't want it", "yes"]),                              # rto
    ("CUSTOMER_NOT_REACHABLE", ["STOP"]),                                          # opted out
    ("CUSTOMER_NOT_REACHABLE", ["you idiots"]),                                    # closed abusive
    ("CUSTOMER_NOT_REACHABLE", ["I want to talk to a human"]),                     # handed to ops
    ("CUSTOMER_NOT_REACHABLE", ["hmm"]),                                           # still open
]


def test_metrics_match_hand_count(start, fake):
    with TestClient(app) as c:
        c.post("/api/login", json={"username": "ops", "password": "dellivery-demo"})
        before = c.get("/api/ops/metrics").json()
        for reason, turns in SCRIPT:
            _, _, _, say = start(reason, "en")
            for t in turns:
                say(t)
        after = c.get("/api/ops/metrics").json()
    d = {k: after[k] - before[k] for k in ("contacted", "resolved", "rescued", "rto_confirmed", "opted_out",
                                           "handed_to_ops", "ndrs_ingested", "est_rto_cost_avoided_inr")}
    assert d == {"contacted": 9, "resolved": 7, "rescued": 4, "rto_confirmed": 1, "opted_out": 1,
                 "handed_to_ops": 1, "ndrs_ingested": 9, "est_rto_cost_avoided_inr": 4 * 175}
    assert after["rescued_pct"] == round(100 * after["rescued"] / after["contacted"], 1)
    assert after["cost_per_rescue_inr"] == 0  # rules only, no LLM
