"""Bonus: outbound voice call for customers who don't reply (browser speech, same agent)."""
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import KEY


def _start(c, fake, reason="CUSTOMER_NOT_REACHABLE", lang="hi"):
    ndr = fake.make_ndr(reason, lang)
    cid = c.post("/api/eval/conversations", json={"awb": ndr["awb"], "tms_api_key": KEY}).json()["conversation_id"]
    return ndr, cid


def _token(cid):
    from app.db import Conversation, SessionLocal
    db = SessionLocal()
    try:
        return db.get(Conversation, cid).chat_token
    finally:
        db.close()


def test_silent_customer_gets_a_call_and_can_book_by_voice(fake):
    with TestClient(app) as c:
        ndr, cid = _start(c, fake)
        c.post(f"/api/eval/conversations/{cid}/advance", json={"minutes": 31})   # reminder
        r = c.post(f"/api/eval/conversations/{cid}/advance", json={"minutes": 95}).json()   # no reply -> call
        assert r["outcome"] == "no_response"
        c.post("/api/login", json={"username": "ops", "password": "dellivery-demo"})
        tl = [e["type"] for e in c.get(f"/api/ops/conversations/{cid}").json()["timeline"]]
        assert "voice_call_placed" in tl

        tok = _token(cid)
        start = c.post(f"/api/call/{tok}/start").json()
        assert start["ok"] and "Dellivery" in start["text"] and start["language"] == "hi"
        r = c.post(f"/api/call/{tok}/say", json={"text": "कल शाम को भेज दीजिए"}).json()   # what speech recognition returns
        assert r["status"] == "active" and "22 दिसंबर" in r["messages"][0]["text"]  # read back before any write
        assert fake.writes(ndr["awb"]) == []
        r = c.post(f"/api/call/{tok}/say", json={"text": "हाँ"}).json()
        assert r["status"] == "closed"
        assert fake.ships[ndr["awb"]]["next_attempt"] == {"date": "2026-12-22", "slot": "evening"}
        tl = [e["type"] for e in c.get(f"/api/ops/conversations/{cid}").json()["timeline"]]
        assert "voice_call_answered" in tl and "voice_call_turn" in tl


def test_no_call_to_opted_out_customer(fake):
    with TestClient(app) as c:
        ndr, cid = _start(c, fake, lang="en")
        c.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
        assert c.post(f"/api/call/{_token(cid)}/start").status_code == 409


def test_call_page_is_served(fake):
    with TestClient(app) as c:
        ndr, cid = _start(c, fake, lang="ta")
        page = c.get(f"/call/{_token(cid)}")
        assert page.status_code == 200 and "SpeechRecognition" in page.text
