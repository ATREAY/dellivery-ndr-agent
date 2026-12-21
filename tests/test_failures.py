"""Dependencies failing: the customer gets a safe reply or a clean error, never a stack trace."""
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app import agent, llm
from app.config import settings
from app.fake_tms import FakeTMS
from app.main import app
from app.tms import TMSClient
from tests.conftest import KEY, MONDAY_10AM


def test_tms_down_at_conversation_start_is_a_clean_503(monkeypatch):
    dead = FakeTMS(fail_rate=1.0, today=MONDAY_10AM.date())
    ndr = dead.make_ndr("CUSTOMER_NOT_REACHABLE", "en")
    monkeypatch.setattr(agent, "client_factory",
                        lambda k: TMSClient(k, transport=dead.transport(), backoff_base=0.0, sleep=lambda s: None))
    with TestClient(app) as c:
        r = c.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": KEY})
    assert r.status_code == 503 and "error" in r.json() and "Traceback" not in r.text


def test_database_down_is_a_clean_503(fake, monkeypatch):
    def boom(*a, **k):
        raise OperationalError("SELECT 1", {}, Exception("connection refused to db host secret-host"))
    monkeypatch.setattr(agent, "handle_message", boom)
    ndr = fake.make_ndr("CUSTOMER_NOT_REACHABLE", "en")
    with TestClient(app, raise_server_exceptions=False) as c:
        cid = c.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": KEY}).json()["conversation_id"]
        r = c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "tomorrow"})
    assert r.status_code == 503 and "secret-host" not in r.text and "Traceback" not in r.text


def test_llm_erroring_falls_back_to_rules(start, fake, monkeypatch):
    monkeypatch.setattr(settings, "llm_base_url", "http://127.0.0.1:9")
    monkeypatch.setattr(settings, "llm_model", "any")
    calls = []
    real = llm.classify

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)
    monkeypatch.setattr(llm, "classify", spy)
    _, _, awb, say = start()
    r = say("hmm lemme think abt it")  # rules don't know this -> LLM is tried -> it fails
    assert calls and r and r[0]  # still a polite reply
    r = say("tomorrow evening")
    say("yes")
    assert fake.ships[awb]["next_attempt"] == {"date": "2026-12-22", "slot": "evening"}
