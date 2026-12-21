from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import KEY


def test_eval_hooks_end_to_end(fake):
    ndr = fake.make_ndr("CUSTOMER_NOT_REACHABLE", None)
    with TestClient(app) as c:
        r = c.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": KEY})
        assert r.status_code == 200
        body = r.json()
        assert body["conversation_id"] and body["messages"][0]["text"]
        cid = body["conversation_id"]
        r = c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Kal shaam ko bhej do"})
        assert "Confirm" in r.json()["messages"][0]["text"]
        r = c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Haan sahi hai"})
        assert r.status_code == 200
    # the write-back finished before the response came back
    assert fake.ships[ndr["awb"]]["next_attempt"] == {"date": "2026-12-22", "slot": "evening"}


def test_eval_unknown_awb_404(fake):
    with TestClient(app) as c:
        r = c.post("/api/eval/conversations", json={"awb": "NOPE", "tms_api_key": KEY})
        assert r.status_code == 404


def test_eval_unknown_conversation_404():
    with TestClient(app) as c:
        assert c.post("/api/eval/conversations/nope/messages", json={"text": "hi"}).status_code == 404


def test_ops_requires_login():
    with TestClient(app) as c:
        assert c.get("/api/ops/conversations").status_code == 401
        assert c.post("/api/login", json={"username": "ops", "password": "wrong"}).status_code == 401
        assert c.post("/api/login", json={"username": "ops", "password": "dellivery-demo"}).status_code == 200
        assert c.get("/api/ops/conversations").status_code == 200
        m = c.get("/api/ops/metrics").json()
        assert {"contacted", "resolved", "rescued_pct", "median_minutes_to_resolve", "cost_per_rescue_inr"} <= set(m)


def test_ops_takeover_and_send(fake):
    ndr = fake.make_ndr()
    with TestClient(app) as c:
        cid = c.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": KEY}).json()["conversation_id"]
        c.post("/api/login", json={"username": "ops", "password": "dellivery-demo"})
        assert c.post(f"/api/ops/conversations/{cid}/send", json={"text": "Hi from the desk"}).status_code == 200
        d = c.get(f"/api/ops/conversations/{cid}").json()
        assert d["conversation"]["human"] is True and d["messages"][-1]["role"] == "ops"
        assert "XXXXXX" in d["shipment"]["phone"]
        r = c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "tomorrow morning"})
        assert r.json()["messages"] == []  # bot stays silent during takeover


def test_head_requests_for_uptime_monitors():
    with TestClient(app) as c:
        assert c.head("/health").status_code == 200
        assert c.head("/", follow_redirects=False).status_code in (200, 307)
