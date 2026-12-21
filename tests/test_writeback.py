"""The 'TMS loses the response to a write that succeeded' scenario, and double-booking."""
from app import writeback
from app.db import Writeback
from app.fake_tms import FakeTMS
from app.tms import TMSClient, tenant_of

KEY = "tms_wbkey1234567"


def mk(fake, retries=6):
    return TMSClient(KEY, transport=fake.transport(), backoff_base=0.0, sleep=lambda s: None, max_retries=retries)


def perform(db, fake, awb, ndr_id, action="reattempt", payload=None, retries=6):
    payload = payload or {"date": "2026-12-22", "slot": "evening", "note": "t"}
    return writeback.perform(db, mk(fake, retries), tenant=tenant_of(KEY), awb=awb, ndr_id=ndr_id,
                             conversation_id=None, action=action, payload=payload)


def test_lost_response_is_verified_not_double_booked(db):
    fake = FakeTMS(lost_rate=1.0)  # every write is applied, every response is lost
    from datetime import date
    fake.today = date(2026, 12, 21)
    n = fake.make_ndr()
    r = perform(db, fake, n["awb"], n["ndr_id"])
    assert r.ok
    assert fake.count(n["awb"], "REATTEMPT_SCHEDULED") == 1
    assert all(c[3] == fake.writes(n["awb"])[0][3] for c in fake.writes(n["awb"]))  # one key, every retry


def test_no_double_reschedule_under_chaos(db):
    from datetime import date
    fake = FakeTMS(fail_rate=0.4, lost_rate=0.4, seed=3)
    fake.today = date(2026, 12, 21)
    for _ in range(60):
        n = fake.make_ndr()
        for _ in range(3):  # caller retries the whole operation too (e.g. duplicate "yes")
            perform(db, fake, n["awb"], n["ndr_id"], retries=2)
        assert fake.count(n["awb"], "REATTEMPT_SCHEDULED") <= 1


def test_second_reattempt_with_different_date_is_not_booked(db):
    from datetime import date
    fake = FakeTMS()
    fake.today = date(2026, 12, 21)
    n = fake.make_ndr()
    assert perform(db, fake, n["awb"], n["ndr_id"]).ok
    r2 = perform(db, fake, n["awb"], n["ndr_id"], payload={"date": "2026-12-23", "slot": "morning", "note": "t"})
    assert fake.count(n["awb"], "REATTEMPT_SCHEDULED") == 1
    assert r2.get("deduped")  # same per-NDR key -> no TMS call at all


def test_confirmed_write_is_not_resent(db):
    fake = FakeTMS()
    n = fake.make_ndr()
    payload = {"line1": "Flat 1, X Road", "landmark": "SBI ATM", "city": "Mumbai", "pincode": "400021"}
    perform(db, fake, n["awb"], n["ndr_id"], "address", payload)
    before = len(fake.writes(n["awb"]))
    perform(db, fake, n["awb"], n["ndr_id"], "address", payload)
    assert len(fake.writes(n["awb"])) == before


def test_reattempt_blocked_after_rto(db):
    fake = FakeTMS()
    n = fake.make_ndr()
    assert perform(db, fake, n["awb"], n["ndr_id"], "rto", {"reason": "x"}).ok
    r = perform(db, fake, n["awb"], n["ndr_id"])
    assert r["status"] == "conflict"
    assert fake.count(n["awb"], "REATTEMPT_SCHEDULED") == 0


def test_tms_down_leaves_row_pending_then_worker_lands_it(db):
    from datetime import date
    fake = FakeTMS(fail_rate=1.0)
    fake.today = date(2026, 12, 21)
    n = fake.make_ndr()
    r = perform(db, fake, n["awb"], n["ndr_id"], retries=1)
    assert r["status"] == "pending"
    row = db.get(Writeback, r["row_id"])
    fake.fail_rate = 0.0
    r2 = writeback.attempt(db, mk(fake), row)
    assert r2.ok and fake.count(n["awb"], "REATTEMPT_SCHEDULED") == 1


def test_business_rejection_is_final(db):
    fake = FakeTMS()
    n = fake.make_ndr()
    r = perform(db, fake, n["awb"], n["ndr_id"], "address",
                {"line1": "1, A", "landmark": "", "city": "X", "pincode": "999999"})
    assert r["status"] == "failed" and r["code"] == "NOT_SERVICEABLE"
