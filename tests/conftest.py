import os
import sys
import tempfile
from datetime import datetime

import pytest

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["TMS_RATE_PER_MIN"] = "1000000"
os.environ["ENABLE_JOBS"] = "false"
os.environ["ENABLE_POLLER"] = "false"
os.environ["TMS_API_KEY"] = "tms_ownkey123456"
os.environ.pop("LLM_BASE_URL", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import agent  # noqa: E402
from app.dates import IST  # noqa: E402
from app.db import SessionLocal, init_db  # noqa: E402
from app.fake_tms import FakeTMS  # noqa: E402
from app.tms import TMSClient, tenant_of  # noqa: E402

init_db()
MONDAY_10AM = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
KEY = "tms_testkey123456"


@pytest.fixture
def fake(monkeypatch):
    f = FakeTMS(today=MONDAY_10AM.date())
    monkeypatch.setattr(agent, "client_factory",
                        lambda k: TMSClient(k, transport=f.transport(), backoff_base=0.0, sleep=lambda s: None,
                                            max_retries=6))
    monkeypatch.setattr(agent, "now_fn", lambda: MONDAY_10AM)
    return f


@pytest.fixture
def db():
    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture
def start(fake, db):
    """start(reason, lang, brand=...) -> (conv, opener, awb, say)"""
    def _start(reason="CUSTOMER_NOT_REACHABLE", lang=None, brand="Plum"):
        ndr = fake.make_ndr(reason, lang, "Asha Verma", brand)
        ship, _ = agent.upsert_shipment(db, ndr, tenant_of(KEY))
        conv, opener = agent.start_conversation(db, ship, KEY, "test")

        def say(text):
            return agent.handle_message(db, conv.id, text)
        return conv, opener, ndr["awb"], say
    return _start
