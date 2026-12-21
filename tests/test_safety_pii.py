"""PII never reaches the LLM or the logs; the output filter blocks promises."""
import json
import logging

import httpx
import respx

from app import agent, llm
from app.config import settings
from app.pii import PIIFilter, mask
from app.safety import violates

CANARY_PHONE = "9876543210"
CANARY_EMAIL = "asha.canary@example.com"


def test_mask_replaces_phone_email_pincode_house_and_name():
    out = mask(f"I am Asha Verma, call {CANARY_PHONE} or {CANARY_EMAIL}, flat 302 pincode 560038", ["Asha Verma"])
    assert CANARY_PHONE not in out and CANARY_EMAIL not in out and "560038" not in out
    assert "Asha" not in out and "302" not in out


def test_llm_prompt_is_masked(start, monkeypatch):
    monkeypatch.setattr(settings, "llm_base_url", "https://llm.test/v1")
    monkeypatch.setattr(settings, "llm_model", "test-model")
    sent = []
    with respx.mock:
        def capture(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
                {"intent": "wants_human", "language": "en"})}}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}})
        respx.post("https://llm.test/v1/chat/completions").mock(side_effect=capture)
        conv, _, _, say = start()
        say(f"Asha here, my number {CANARY_PHONE}, mail {CANARY_EMAIL}, please arrange xyzzy")
    assert sent, "LLM fallback should have been called for an unrecognised message"
    body = json.dumps(sent[0], ensure_ascii=False)
    assert CANARY_PHONE not in body and CANARY_EMAIL not in body and "Asha" not in body
    assert conv.llm_calls == 1 and conv.llm_cost_inr > 0


def test_llm_output_cannot_invent_intents(monkeypatch):
    monkeypatch.setattr(settings, "llm_base_url", "https://llm.test/v1")
    monkeypatch.setattr(settings, "llm_model", "m")
    with respx.mock:
        respx.post("https://llm.test/v1/chat/completions").mock(return_value=httpx.Response(200, json={
            "choices": [{"message": {"content": '{"intent": "give_discount", "slot": "midnight"}'}}]}))
        r = llm.classify("hello", "ctx")
    assert r["intent"] == "unclear" and r["slot"] is None


def test_llm_failure_falls_back_to_rules(monkeypatch, start):
    monkeypatch.setattr(settings, "llm_base_url", "https://llm.test/v1")
    monkeypatch.setattr(settings, "llm_model", "m")
    with respx.mock:
        respx.post("https://llm.test/v1/chat/completions").mock(return_value=httpx.Response(429))
        _, _, _, say = start()
        assert say("xyzzy plugh")  # still answers (asks again) instead of crashing


def test_logs_are_masked(caplog):
    f = PIIFilter()
    rec = logging.LogRecord("x", logging.INFO, __file__, 1, "customer %s said %s", (CANARY_PHONE, "hi"), None)
    f.filter(rec)
    assert CANARY_PHONE not in rec.getMessage()


def test_timeline_masks_customer_text(start, db):
    from app.db import Event
    conv, _, _, say = start()
    say(f"call me on {CANARY_PHONE}")
    texts = json.dumps([e.detail for e in db.query(Event).filter(Event.conversation_id == conv.id)])
    assert CANARY_PHONE not in texts


def test_output_filter_catches_promises():
    for bad in ["We will give you a 10% discount", "You'll get a refund tomorrow", "free delivery on this order",
                "refund kar denge", "हम छूट देंगे", "தள்ளுபடி தருவோம்"]:
        assert violates(bad), bad
    for ok in ["I can't change the price or add anything extra to this order.", "Ho gaya! ₹399 ready rakhiye."]:
        assert not violates(ok), ok


def test_every_template_passes_the_filter():
    from app.templates import T
    for key, langs in T.items():
        for lang, text in langs.items():
            assert not violates(text), (key, lang)


def test_contact_details_and_their_labels_never_reach_the_address(start, fake):
    _, _, awb, say = start("ADDRESS_ISSUE", "en")
    r = say("Flat 77, Canary Towers, Andheri, Mumbai 400053, near Zebra Park. my no 9876501234, mail canary@example.com")
    assert "my no" not in r[0] and "mail" not in r[0] and "9876501234" not in r[0]
    say("yes")
    assert fake.ships[awb]["address"]["line1"] == "Flat 77, Canary Towers, Andheri"
