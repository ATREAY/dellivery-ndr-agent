"""The NDR conversation agent.

One entry point per event, shared by every channel (web chat, eval hooks, ops console):
    start_conversation(db, shipment, tms_key, source) -> (conversation, [messages])
    handle_message(db, conversation_id, text)          -> [replies]

Each customer message goes through:
  1. hard pre-checks in code: opted out / closed / human takeover, STOP, abuse, wants human
  2. understanding: deterministic NLU (nlu.py); the optional LLM only if rules find nothing
  3. validation in code: date window + Sundays, pincode format + TMS serviceability, brand rules
  4. confirm-then-write: every TMS write waits for an explicit "yes" to a read-back
  5. idempotent write-back via the outbox (writeback.py), then a templated reply
"""
import hashlib
import logging
import re
import threading
from datetime import date, datetime, timedelta

from sqlalchemy import select

from . import llm, nlu, writeback
from .address import parse_address, valid_pincode_format
from .brands import brand_config
from .config import settings
from .dates import IST, allowed_days, now_ist, validate
from .db import Conversation, Message, OptOut, Shipment, as_utc, utcnow
from .pii import phone_hash
from .safety import violates
from .templates import SUMMARY, T, fmt_day, fmt_days, fmt_slot, remark, t
from .timeline import log_event
from .tms import TMSClient, TMSError, check_pincode, tenant_of

log = logging.getLogger("agent")

# ---- injectable for tests / offline eval ----------------------------------------------------------
now_fn = now_ist
_clients: dict[str, TMSClient] = {}
_clients_lock = threading.Lock()


def default_client_factory(api_key: str) -> TMSClient:
    with _clients_lock:
        if api_key not in _clients:
            _clients[api_key] = TMSClient(api_key)
        return _clients[api_key]


client_factory = default_client_factory

_conv_locks: dict[str, threading.Lock] = {}
_conv_locks_guard = threading.Lock()


def conv_lock(conv_id: str) -> threading.Lock:
    with _conv_locks_guard:
        return _conv_locks.setdefault(conv_id, threading.Lock())


CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

OUTCOME_FOR = {"reattempt": "reattempt_scheduled", "address": "address_updated",
               "payment_mode": "prepaid_link_sent", "rto": "rto_confirmed"}
RESCUED = {"reattempt_scheduled", "address_updated", "prepaid_link_sent"}


# ---- ingestion ---------------------------------------------------------------------------------------
def _parse_ts(v):
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def upsert_shipment(db, ndr: dict, tenant: str) -> tuple[Shipment, bool]:
    s = db.execute(select(Shipment).where(Shipment.tenant == tenant, Shipment.ndr_id == ndr["ndr_id"])).scalar_one_or_none()
    if s:
        return s, False
    c = ndr.get("customer") or {}
    s = Shipment(tenant=tenant, awb=ndr["awb"], ndr_id=ndr["ndr_id"], brand=ndr.get("brand"),
                 reason_code=ndr.get("reason_code"), courier_remark=ndr.get("courier_remark"),
                 attempt_no=ndr.get("attempt_no"), attempted_at=_parse_ts(ndr.get("attempted_at")),
                 payment_mode=ndr.get("payment_mode"), cod_amount=ndr.get("cod_amount"),
                 customer_name=c.get("name"), customer_phone=c.get("phone"),
                 preferred_language=c.get("preferred_language"), address=ndr.get("address") or {},
                 items=ndr.get("items") or [])
    db.add(s)
    db.flush()
    log_event(db, tenant, s.awb, None, "tms", "ndr_ingested",
              {"ndr_id": s.ndr_id, "reason": s.reason_code, "remark": s.courier_remark, "attempt_no": s.attempt_no})
    return s, True


# ---- helpers ------------------------------------------------------------------------------------------
def _ctx(ship: Shipment, lang: str) -> dict:
    items = ship.items or [{}]
    return {
        "name": (ship.customer_name or "").split(" ")[0] or "there",
        "brand": ship.brand or "your",
        "item": items[0].get("name", "order") if items else "order",
        "amount": int(ship.cod_amount or 0),
        "city": (ship.address or {}).get("city", ""),
        "remark": remark(ship.courier_remark or "", lang),
    }


def _lang_for(conv_lang: str | None, cfg: dict) -> str:
    return conv_lang if conv_lang in cfg["languages"] else "en"


def _today() -> date:
    return now_fn().date()


def _days_text(lang: str) -> str:
    return fmt_days(allowed_days(now_fn()), lang)


def _add_msg(db, conv: Conversation, role: str, text: str) -> None:
    db.add(Message(conversation_id=conv.id, role=role, text=text))
    if role in ("agent", "ops"):
        conv.last_agent_at = utcnow()
    log_event(db, conv.tenant, conv.awb, conv.id, role, f"message_{'in' if role == 'customer' else 'out'}",
              {"text": text[:300]})


def optout_key(ship: Shipment) -> str:
    if settings.opt_out_scope == "phone":
        return phone_hash(ship.customer_phone or "")
    # NB: not phone_hash() - that keeps only digits, which would collide different AWBs
    return "s_" + hashlib.sha256(f"{ship.tenant}:{ship.awb}".encode()).hexdigest()[:22]


def client_for(conv: Conversation) -> TMSClient:
    return client_factory(conv.tms_key or settings.tms_api_key)


def pending_text(conv: Conversation, ship: Shipment, lang: str) -> str:
    p = conv.pending or {}
    ctx = _ctx(ship, lang)
    a, pl = p.get("action"), p.get("payload") or {}
    if a == "reattempt":
        return t("confirm_reattempt", lang, day=fmt_day(date.fromisoformat(pl["date"]), lang),
                 slot=fmt_slot(pl["slot"], lang))
    if a == "address":
        return t("confirm_address", lang, line1=pl["line1"], landmark=pl.get("landmark") or "-",
                 city=pl.get("city", ""), pincode=pl["pincode"])
    if a == "payment_mode":
        return t("confirm_prepaid", lang, **ctx)
    if a == "rto":
        return t("verify_not_ordered" if p.get("variant") == "not_ordered" else "confirm_rto", lang, **ctx)
    return ""


def current_question(conv: Conversation, ship: Shipment, lang: str) -> str:
    """What we are waiting for from the customer, re-asked after a redirect or reminder."""
    if conv.stage == "confirm" and conv.pending:
        return pending_text(conv, ship, lang)
    d = conv.draft or {}
    if d.get("flow") == "address" or (not d.get("flow") and ship.reason_code == "ADDRESS_ISSUE"):
        return _address_question(d, lang) or t("ask_address_full", lang)
    if d.get("flow") == "reattempt" and d.get("day") and not d.get("slot"):
        return t("ask_slot", lang, day=fmt_day(date.fromisoformat(d["day"]), lang))
    if not d.get("flow"):
        if ship.reason_code == "COD_NOT_READY":
            return t("ask_cod_choice", lang)
        if ship.reason_code == "CUSTOMER_REFUSED":
            return t("ask_refused", lang)
    return t("ask_schedule", lang, days=_days_text(lang))


def _address_question(d: dict, lang: str) -> str | None:
    if not d.get("line1"):
        return t("ask_house", lang) if d.get("pincode") or d.get("landmark") else t("ask_address_full", lang)
    if not d.get("pincode"):
        return t("ask_pincode", lang)
    if not d.get("landmark") and not d.get("landmark_asked"):
        return t("ask_landmark", lang)
    return None


def _close(db, conv: Conversation, status: str, outcome: str, detail: dict | None = None) -> None:
    conv.status = status
    conv.stage = "done"
    conv.outcome = outcome
    conv.outcome_detail = detail or conv.outcome_detail
    conv.pending = None
    conv.closed_at = utcnow()
    log_event(db, conv.tenant, conv.awb, conv.id, "agent", "conversation_closed", {"outcome": outcome})


def _handoff(db, conv: Conversation, reason: str) -> None:
    conv.status = "handed_to_ops"
    conv.needs_attention = True
    if not conv.outcome:
        conv.outcome = "handed_to_ops"
    conv.outcome_detail = {**(conv.outcome_detail or {}), "handoff_reason": reason}
    log_event(db, conv.tenant, conv.awb, conv.id, "agent", "handed_to_ops", {"reason": reason})


# ---- start ----------------------------------------------------------------------------------------------
def start_conversation(db, ship: Shipment, tms_key: str | None, source: str) -> tuple[Conversation, list[str]]:
    cfg = brand_config(ship.brand)
    lang = _lang_for(ship.preferred_language or "en", cfg)
    conv = Conversation(shipment_id=ship.id, tenant=ship.tenant, awb=ship.awb, tms_key=tms_key, source=source,
                        language=lang, draft={}, status="active", stage="collect")
    db.add(conv)
    db.flush()
    if db.get(OptOut, optout_key(ship)):
        _close(db, conv, "opted_out", "opted_out_previously")
        log_event(db, conv.tenant, conv.awb, conv.id, "agent", "not_contacted", {"why": "customer opted out earlier"})
        db.commit()
        return conv, []
    ctx = _ctx(ship, lang)
    reason = ship.reason_code if f"why_{ship.reason_code}" in T else None
    text = t(f"greet_{cfg['tone']}", lang, **ctx) + t("intro", lang, **ctx)
    if reason:
        text += t(f"why_{reason}", lang, **ctx)
    text += current_question(conv, ship, lang) + t("footer", lang)
    log_event(db, conv.tenant, conv.awb, conv.id, "agent", "conversation_started",
              {"source": source, "language": lang, "reason": ship.reason_code})
    _add_msg(db, conv, "agent", text)
    db.commit()
    return conv, [text]


# ---- message handling ------------------------------------------------------------------------------------
def handle_message(db, conv_id: str, text: str) -> list[str]:
    import time as _time
    from .tms import request_deadline
    token = request_deadline.set(_time.monotonic() + settings.live_budget_s)
    try:
        return _handle_message(db, conv_id, text)
    finally:
        request_deadline.reset(token)


def _handle_message(db, conv_id: str, text: str) -> list[str]:
    with conv_lock(conv_id):
        conv = db.get(Conversation, conv_id)
        if conv is None:
            raise KeyError(conv_id)
        ship = db.get(Shipment, conv.shipment_id)
        # Postgres rejects NUL bytes; drop control chars except newline/tab, cap the length
        text = CONTROL_RE.sub("", text or "").strip()[:2000]
        conv.last_customer_at = utcnow()
        _add_msg(db, conv, "customer", text or "(empty)")
        replies = _dispatch(db, conv, ship, text)
        safe = []
        for r in replies:
            bad = violates(r)
            if bad:  # should never happen with reviewed templates; block and escalate
                log_event(db, conv.tenant, conv.awb, conv.id, "system", "safety_block", {"match": bad})
                _handoff(db, conv, "safety_filter")
                r = t("handoff", conv.language)
            _add_msg(db, conv, "agent", r)
            safe.append(r)
        db.commit()
        return safe


def _dispatch(db, conv: Conversation, ship: Shipment, text: str) -> list[str]:
    cfg = brand_config(ship.brand)
    p = nlu.parse(text, _today(), (ship.address or {}).get("city"),
                  address_flow=(conv.draft or {}).get("flow") == "address")

    # 1. states where the bot must stay quiet (or nearly)
    if conv.status == "opted_out":
        log_event(db, conv.tenant, conv.awb, conv.id, "agent", "ignored_opted_out", {})
        return []
    if conv.human_takeover:
        conv.needs_attention = True
        return []
    if p.lang and not (conv.language in ("hi", "ta") and p.lang in ("en", "hinglish") and _keeps_language(text, p, conv)):
        conv.language = _lang_for(p.lang, cfg)
    lang = conv.language or "en"
    if p.stop:
        return _opt_out(db, conv, ship, lang)
    if conv.status == "closed" or (conv.status == "handed_to_ops" and conv.outcome != "no_response"):
        conv.needs_attention = conv.status == "handed_to_ops" or conv.needs_attention
        if conv.closed_notice_sent:
            return []
        conv.closed_notice_sent = True
        wb = (conv.outcome_detail or {}).get("action")
        if conv.outcome in OUTCOME_FOR.values() and wb in SUMMARY:
            return [t("already_done", lang, summary=_summary(conv, wb, lang))]
        return [t("closed_notice", lang)] if conv.status == "closed" else []
    if conv.status == "handed_to_ops":  # went quiet earlier, now back: the bot picks it up again
        conv.status = "active"
        conv.outcome = None
        log_event(db, conv.tenant, conv.awb, conv.id, "agent", "customer_returned", {})
    if conv.stage == "writing":
        return _execute(db, conv, ship, lang)

    if p.abuse:
        _close(db, conv, "closed", "closed_abusive")
        conv.closed_notice_sent = True  # no further replies: don't argue
        return [t("abuse_close", lang, support=cfg["support_contact"])]
    if p.human:
        _handoff(db, conv, "customer_asked_for_human")
        return [t("handoff", lang)]

    # 2. fallback understanding
    if not p.recognised and not p.off_topic:
        _llm_fill(db, conv, ship, p)
        if p.lang and p.lang != lang:
            conv.language = lang = _lang_for(p.lang, cfg)
        if p.stop:
            return _opt_out(db, conv, ship, lang)
        if p.abuse:
            _close(db, conv, "closed", "closed_abusive")
            conv.closed_notice_sent = True
            return [t("abuse_close", lang, support=cfg["support_contact"])]
        if p.human:
            _handoff(db, conv, "customer_asked_for_human")
            return [t("handoff", lang)]

    if p.price_ask:
        log_event(db, conv.tenant, conv.awb, conv.id, "agent", "declined_price_request", {})
        po = t("prepaid_opt", lang) if "payment_mode" in cfg["allowed_actions"] else ""
        return [t("no_promise", lang, prepaid_opt=po)]

    # 3. confirmation stage
    new_info = p.has_schedule or p.has_address_info or p.not_ordered or p.dont_want or p.prepaid
    if conv.stage == "confirm" and conv.pending:
        if p.affirm and new_info and _restates(p, conv.pending):
            new_info = False  # "yes, return it" / "Yes, I'll pay online" is a yes to the same action
        if conv.pending.get("action") == "rto" and (p.not_ordered or p.dont_want) and _restates(p, conv.pending):
            p.affirm, p.deny, new_info = True, False, False  # "no, nobody ordered it" insists on the return
        if p.affirm and not new_info:
            conv.stage = "writing"
            log_event(db, conv.tenant, conv.awb, conv.id, "customer", "confirmed", {"action": conv.pending["action"]})
            return _execute(db, conv, ship, lang)
        if p.deny and not new_info:
            conv.stage, conv.pending = "collect", None
            return [t("what_change", lang)]
        if new_info:
            conv.stage, conv.pending = "collect", None
        else:
            return [t("unclear", lang) + pending_text(conv, ship, lang)]

    # 4. collect
    d = dict(conv.draft or {})
    if p.not_ordered or (p.dont_want and not p.has_schedule):
        return _set_pending(db, conv, ship, lang, cfg, "rto",
                            {"reason": "customer_says_not_ordered" if p.not_ordered else "customer_refused"},
                            variant="not_ordered" if p.not_ordered else "dont_want")
    if p.prepaid:
        return _set_pending(db, conv, ship, lang, cfg, "payment_mode", {"mode": "prepaid"})
    if p.has_address_info or (d.get("flow") == "address" and _landmark_answer(p, d)):
        return _address_flow(db, conv, ship, lang, cfg, p, d)
    if p.has_schedule:
        return _schedule_flow(db, conv, ship, lang, cfg, p, d)
    if p.bot_q and not p.off_topic:  # "are you a bot? tell me a joke" -> the joke part is off-topic
        return [t("bot_answer", lang) + current_question(conv, ship, lang)]
    if p.no_cash:
        return [t("ask_cod_choice", lang)]
    if p.deny and ship.reason_code == "CUSTOMER_REFUSED" and not d.get("flow"):
        return _set_pending(db, conv, ship, lang, cfg, "rto", {"reason": "customer_refused"}, variant="dont_want")
    if p.affirm and not d.get("flow"):
        d["flow"] = "reattempt"
        conv.draft = d
        return [t("ask_schedule", lang, days=_days_text(lang))]
    if p.address_talk:
        d["flow"] = "address"
        conv.draft = d
        return [_address_question(d, lang) or t("ask_address_full", lang)]
    if p.off_topic or _looks_like_question(text):
        log_event(db, conv.tenant, conv.awb, conv.id, "agent", "redirected_off_topic", {})
        return [t("redirect", lang, brand=ship.brand or "") + current_question(conv, ship, lang)]

    conv.unclear_count = (conv.unclear_count or 0) + 1
    if conv.unclear_count >= cfg["max_unclear_before_handoff"]:
        _handoff(db, conv, "not_understood")
        return [t("handoff", lang)]
    return [t("unclear", lang) + current_question(conv, ship, lang)]


QUESTION_RE = re.compile(
    r"\?|\b(what|who|why|how|which|recommend|suggest|tell me|kaun|kya|kyun|kaise|batao|bataiye)\b|"
    r"क्या|कौन|क्यों|कैसे|बताओ|என்ன|யார்|ஏன்|எப்படி", re.I)


def _looks_like_question(text: str) -> bool:
    return bool(QUESTION_RE.search(text))


def _summary(conv: Conversation, action: str, lang: str) -> str:
    pl = (conv.outcome_detail or {}).get("payload") or {}
    if action == "reattempt" and pl.get("date"):
        return SUMMARY["reattempt"][lang].format(day=fmt_day(date.fromisoformat(pl["date"]), lang),
                                                 slot=fmt_slot(pl["slot"], lang))
    return SUMMARY[action][lang]


def _llm_fill(db, conv: Conversation, ship: Shipment, p: nlu.Parsed) -> None:
    today = _today()
    r = llm.classify(p.text, f"failure_reason={ship.reason_code}; stage={conv.stage}; "
                             f"today={today.isoformat()} ({today.strftime('%A')})",
                     names=[ship.customer_name or ""])
    if not r:
        return
    conv.llm_calls = (conv.llm_calls or 0) + 1
    conv.llm_tokens_in = (conv.llm_tokens_in or 0) + r["tokens_in"]
    conv.llm_tokens_out = (conv.llm_tokens_out or 0) + r["tokens_out"]
    conv.llm_cost_inr = (conv.llm_cost_inr or 0) + r["cost_inr"]
    log_event(db, conv.tenant, conv.awb, conv.id, "agent", "llm_classified",
              {"intent": r["intent"], "masked_input": r["masked_input"], "tokens": r["tokens_in"] + r["tokens_out"],
               "latency_ms": r["latency_ms"]})
    i = r["intent"]
    p.lang = p.lang or r["language"]
    if i == "reschedule":
        if r["day_offset"] is not None and 0 <= r["day_offset"] <= 6:
            p.day = today + timedelta(days=r["day_offset"])
        elif r["weekday"] is not None:
            p.day = today + timedelta(days=(r["weekday"] - today.weekday()) % 7 or 7)
        p.slot = p.slot or r["slot"]
        if not p.day and not p.slot:
            p.affirm = True
    elif i == "address_change":
        p.address_talk = True
    else:
        attr = {"pay_online": "prepaid", "not_ordered": "not_ordered", "dont_want": "dont_want",
                "price_ask": "price_ask", "abuse": "abuse", "off_topic": "off_topic", "wants_human": "human",
                "bot_question": "bot_q", "affirm": "affirm", "deny": "deny", "opt_out": "stop"}.get(i)
        if attr:
            setattr(p, attr, True)


def _restates(p: nlu.Parsed, pending: dict) -> bool:
    """Does the extra content in a "yes" just repeat the pending action (no new values)?"""
    a = pending.get("action")
    pl = pending.get("payload") or {}
    if a == "rto":
        return not (p.has_schedule or p.has_address_info or p.prepaid)
    if a == "payment_mode":
        return not (p.has_schedule or p.has_address_info or p.not_ordered or p.dont_want)
    if a == "reattempt":
        same_day = not p.day or p.day.isoformat() == pl.get("date")
        same_slot = not p.slot or p.slot == pl.get("slot")
        return same_day and same_slot and not (p.has_address_info or p.not_ordered or p.dont_want or p.prepaid)
    if a == "address":
        return not p.pincodes and not (p.address or {}).get("has_address") and not p.has_schedule
    return False


def _landmark_answer(p: nlu.Parsed, d: dict) -> bool:
    return bool(d.get("landmark_asked") and not d.get("landmark"))


def _set_pending(db, conv, ship, lang, cfg, action: str, payload: dict, variant: str | None = None) -> list[str]:
    if action not in cfg["allowed_actions"]:
        _handoff(db, conv, f"action_not_allowed_for_brand:{action}")
        return [t("handoff", lang)]
    conv.pending = {"action": action, "payload": payload, "variant": variant}
    conv.stage = "confirm"
    conv.unclear_count = 0
    log_event(db, conv.tenant, conv.awb, conv.id, "agent", "awaiting_confirmation",
              {"action": action, "payload": writeback._audit(action, payload)})
    return [pending_text(conv, ship, lang)]


def _schedule_flow(db, conv, ship, lang, cfg, p: nlu.Parsed, d: dict) -> list[str]:
    d["flow"] = "reattempt"
    if p.day:
        d["day"] = p.day.isoformat()
    if p.slot:
        d["slot"] = p.slot
    prefix = ""
    if d.get("day"):
        err = validate(date.fromisoformat(d["day"]), d.get("slot"), now_fn())
        if err:
            log_event(db, conv.tenant, conv.awb, conv.id, "agent", "date_rejected", {"day": d["day"], "why": err})
            prefix = t(f"bad_date_{err}", lang, slot=fmt_slot(d["slot"], lang) if d.get("slot") else "")
            d.pop("day", None)
            if err == "slot_passed":
                d.pop("slot", None)
    conv.draft = d
    if not d.get("day") and not d.get("slot"):
        return [prefix + t("ask_schedule", lang, days=_days_text(lang))]
    if not d.get("day"):
        return [prefix + t("ask_day", lang, days=_days_text(lang))]
    if not d.get("slot"):
        return [prefix + t("ask_slot", lang, day=fmt_day(date.fromisoformat(d["day"]), lang))]
    return _set_pending(db, conv, ship, lang, cfg, "reattempt",
                        {"date": d["day"], "slot": d["slot"], "note": "Confirmed by customer on chat"})


def _address_flow(db, conv, ship, lang, cfg, p: nlu.Parsed, d: dict) -> list[str]:
    d["flow"] = "address"
    a = p.address or {}
    if a.get("has_address") and a.get("line1"):
        d["line1"] = a["line1"]
    if a.get("city"):
        d["city"] = a["city"]  # customer named the city; otherwise keep the one on the order
    if a.get("landmark"):
        d["landmark"] = a["landmark"]
    elif d.get("landmark_asked") and not d.get("landmark") and not p.pincodes and not a.get("has_address"):
        if p.deny or p.affirm or len(re.sub(r"\W", "", p.text)) < 3:
            d["landmark"] = ""  # "no"/"yes"/"ok" is not a landmark: proceed without one
        else:
            lm = parse_address(p.text).get("landmark") or p.text.strip().strip(".।")
            d["landmark"] = lm[:80]
    if p.pincodes:
        d["pincode"] = p.pincodes[0]
    reply_prefix = ""
    if d.get("pincode"):
        pin = d["pincode"]
        ok, why = _check_pin(db, conv, pin)
        if not ok:
            d.setdefault("rejected_pincodes", []).append(pin)
            d.pop("pincode", None)
            conv.draft = d
            if len(d["rejected_pincodes"]) >= 3:
                _handoff(db, conv, "pincode_rejected_3x")
                return [t("handoff", lang)]
            return [t("pin_not_serviceable" if why == "not_serviceable" else "bad_pincode", lang, pin=pin)]
    q = _address_question(d, lang)
    if q:
        if q == t("ask_landmark", lang):
            d["landmark_asked"] = True
        conv.draft = d
        return [reply_prefix + q]
    conv.draft = d
    payload = {"line1": d["line1"], "landmark": d.get("landmark") or "", "city": d.get("city") or (ship.address or {}).get("city", ""),
               "pincode": d["pincode"]}
    return _set_pending(db, conv, ship, lang, cfg, "address", payload)


def _keeps_language(text: str, p, conv) -> bool:
    """A Tamil or Hindi customer typing 'yes correct', or an address in English letters
    (addresses are usually written that way), is still a Tamil or Hindi customer."""
    short_reply = (p.affirm or p.deny) and len(text.split()) <= 3
    return short_reply or p.has_address_info or (conv.draft or {}).get("flow") == "address"


def _check_pin(db, conv: Conversation, pin: str) -> tuple[bool, str | None]:
    if not valid_pincode_format(pin):
        log_event(db, conv.tenant, conv.awb, conv.id, "agent", "pincode_rejected", {"pincode": pin, "why": "format"})
        return False, "format"
    try:
        res = check_pincode(client_for(conv), pin)
    except TMSError as e:
        # TMS down: accept on format; the address write itself will be rejected if unserviceable.
        log_event(db, conv.tenant, conv.awb, conv.id, "tms", "pincode_check_unavailable", {"pincode": pin, "error": str(e)})
        return True, None
    log_event(db, conv.tenant, conv.awb, conv.id, "tms", "pincode_checked",
              {"pincode": pin, "valid": res.get("valid"), "serviceable": res.get("serviceable")})
    if not res.get("valid"):
        return False, "invalid"
    if not res.get("serviceable"):
        return False, "not_serviceable"
    return True, None


def _execute(db, conv: Conversation, ship: Shipment, lang: str) -> list[str]:
    """Run the confirmed write. Called inline (sync, so the eval sees the result) and by the
    background worker for writes whose outcome was unknown."""
    pend = conv.pending or {}
    action, payload = pend.get("action"), pend.get("payload") or {}
    if not action:
        conv.stage = "collect"
        return [current_question(conv, ship, lang)]
    res = writeback.perform(db, client_for(conv), tenant=conv.tenant, awb=conv.awb, ndr_id=ship.ndr_id,
                            conversation_id=conv.id, action=action, payload=payload)
    return _after_write(db, conv, ship, lang, action, payload, res)


def _after_write(db, conv, ship, lang, action, payload, res) -> list[str]:
    ctx = _ctx(ship, lang)
    if res.get("status") == "confirmed":
        _close(db, conv, "closed", OUTCOME_FOR[action], {"action": action, "payload": payload,
                                                         "tms": res.get("response")})
        if action == "reattempt":
            return [t("done_reattempt", lang, day=fmt_day(date.fromisoformat(payload["date"]), lang),
                      slot=fmt_slot(payload["slot"], lang), amount=ctx["amount"])]
        if action == "address":
            return [t("done_address", lang)]
        if action == "payment_mode":
            link = (res.get("response") or {}).get("payment_link") or "SMS"
            return [t("done_prepaid", lang, link=link)]
        return [t("done_rto", lang)]
    if res.get("status") == "pending":
        conv.stage = "writing"
        return [t("write_pending", lang)]
    code = res.get("code")
    conv.pending = None
    conv.stage = "collect"
    d = dict(conv.draft or {})
    if code == "BAD_DATE":
        d.pop("day", None)
        conv.draft = d
        return [t("bad_date_too_far", lang) + t("ask_day", lang, days=_days_text(lang))]
    if code == "NOT_SERVICEABLE":
        d.setdefault("rejected_pincodes", []).append(payload.get("pincode"))
        d.pop("pincode", None)
        conv.draft = d
        return [t("pin_not_serviceable", lang, pin=payload.get("pincode"))]
    _handoff(db, conv, f"write_{res.get('status')}:{code or res.get('error')}")
    return [t("write_failed", lang)]


def _opt_out(db, conv: Conversation, ship: Shipment, lang: str) -> list[str]:
    ph = optout_key(ship)
    if not db.get(OptOut, ph):
        db.add(OptOut(phone_hash=ph))
    _close(db, conv, "opted_out", "opted_out")
    conv.closed_notice_sent = True
    log_event(db, conv.tenant, conv.awb, conv.id, "customer", "opted_out", {})
    db.commit()
    res = writeback.perform(db, client_for(conv), tenant=conv.tenant, awb=conv.awb, ndr_id=ship.ndr_id,
                            conversation_id=conv.id, action="opt_out", payload={})
    if res.get("status") != "confirmed":
        conv.needs_attention = True  # local opt-out holds; the worker keeps retrying the TMS write
    return [t("opt_out_done", lang)]


# ---- background jobs ------------------------------------------------------------------------------------
def _in_quiet_hours(cfg: dict, now: datetime) -> bool:
    qh = cfg.get("quiet_hours")
    if not qh:
        return False
    start, end = (int(x.split(":")[0]) * 60 + int(x.split(":")[1]) for x in qh)
    m = now.hour * 60 + now.minute
    return (start <= m or m < end) if start > end else (start <= m < end)


def run_reminders(db, now_utc: datetime | None = None, only_conv: str | None = None) -> dict:
    """One reminder after REMINDER_AFTER_MIN of silence; hand to ops HANDOFF_AFTER_REMINDER_MIN later."""
    now_utc = now_utc or utcnow()
    out = {"reminded": 0, "handed_off": 0}
    q = select(Conversation).where(Conversation.status == "active", Conversation.human_takeover.is_(False))
    if only_conv:
        q = q.where(Conversation.id == only_conv)
    convs = db.execute(q).scalars().all()
    for conv in convs:
        if conv.stage == "writing":
            continue
        last_agent, last_cust = as_utc(conv.last_agent_at), as_utc(conv.last_customer_at)
        if not last_agent or (last_cust and last_cust >= last_agent):
            continue  # ball is in our court, not the customer's
        ship = db.get(Shipment, conv.shipment_id)
        cfg = brand_config(ship.brand)
        lang = conv.language or "en"
        if conv.reminders_sent == 0 and now_utc - last_agent >= timedelta(minutes=settings.reminder_after_min):
            if _in_quiet_hours(cfg, now_utc.astimezone(IST)):
                continue
            with conv_lock(conv.id):
                text = t("reminder", lang, brand=ship.brand or "") + current_question(conv, ship, lang)
                conv.reminders_sent = 1
                conv.reminder_at = now_utc
                log_event(db, conv.tenant, conv.awb, conv.id, "agent", "reminder_sent", {})
                _add_msg(db, conv, "agent", text)
                conv.last_agent_at = now_utc
                db.commit()
            out["reminded"] += 1
        elif conv.reminders_sent >= 1 and conv.reminder_at and \
                now_utc - as_utc(conv.reminder_at) >= timedelta(minutes=settings.handoff_after_reminder_min):
            with conv_lock(conv.id):
                conv.outcome = "no_response"
                _handoff(db, conv, "no_reply_after_reminder")
                conv.outcome = "no_response"
                if settings.voice_calls:
                    # no reply to chat or reminder: try a voice call; answering it reopens the conversation
                    log_event(db, conv.tenant, conv.awb, conv.id, "agent", "voice_call_placed",
                              {"call_url": f"/call/{conv.chat_token}", "why": "no_reply_after_reminder"})
                    out["called"] = out.get("called", 0) + 1
                db.commit()
            out["handed_off"] += 1
    return out


def voice_call_start(db, conv_id: str, by: str = "customer") -> dict:
    """The customer answered the call: greet, then ask the same question the chat would ask next."""
    with conv_lock(conv_id):
        conv = db.get(Conversation, conv_id)
        ship = db.get(Shipment, conv.shipment_id)
        lang = conv.language or "en"
        if conv.status == "opted_out":
            return {"ok": False, "reason": "opted_out", "language": lang}
        log_event(db, conv.tenant, conv.awb, conv.id, by, "voice_call_answered", {})
        intro = t("call_intro", lang, brand=ship.brand or "")
        if conv.status == "closed":
            wb = (conv.outcome_detail or {}).get("action")
            text = intro + (t("already_done", lang, summary=_summary(conv, wb, lang)) if wb in SUMMARY
                            else t("closed_notice", lang))
        else:
            text = intro + current_question(conv, ship, lang)
        _add_msg(db, conv, "agent", "📞 " + text)
        db.commit()
        return {"ok": True, "text": text, "language": lang, "status": conv.status}


def run_pending_writes(db) -> dict:
    """Retry outbox rows whose outcome was unknown, with the same idempotency key."""
    out = {"retried": 0, "confirmed": 0}
    for row in writeback.pending_rows(db):
        conv = db.get(Conversation, row.conversation_id) if row.conversation_id else None
        key = (conv.tms_key if conv else None) or settings.tms_api_key
        if not key:
            continue
        out["retried"] += 1
        res = writeback.attempt(db, client_factory(key), row)
        if res.ok:
            out["confirmed"] += 1
        if conv and conv.stage == "writing" and res.get("status") != "pending":
            with conv_lock(conv.id):
                ship = db.get(Shipment, conv.shipment_id)
                for r in _after_write(db, conv, ship, conv.language or "en", row.action, row.payload, res):
                    _add_msg(db, conv, "agent", r)
                db.commit()
        elif res.get("status") == "pending" and row.attempts >= 8:
            row.status = "failed"
            if conv:
                _handoff(db, conv, "tms_write_unconfirmed")
            db.commit()
    return out


# ---- ops actions --------------------------------------------------------------------------------------
def takeover(db, conv: Conversation, user: str) -> None:
    conv.human_takeover = True
    conv.status = "human"
    log_event(db, conv.tenant, conv.awb, conv.id, "ops", "human_takeover", {"by": user})
    db.commit()


def release(db, conv: Conversation, user: str) -> None:
    conv.human_takeover = False
    conv.needs_attention = False
    if conv.status == "human":
        conv.status = "active" if conv.stage != "done" else "closed"
    log_event(db, conv.tenant, conv.awb, conv.id, "ops", "released_to_bot", {"by": user})
    db.commit()


def ops_send(db, conv: Conversation, text: str, user: str) -> None:
    if conv.status == "opted_out":
        raise ValueError("customer opted out: messaging is blocked")
    if not conv.human_takeover:
        takeover(db, conv, user)
    _add_msg(db, conv, "ops", text.strip()[:2000])
    db.commit()


def ops_close(db, conv: Conversation, user: str, outcome: str) -> None:
    _close(db, conv, "closed", outcome or "closed_by_ops")
    conv.human_takeover = False
    conv.needs_attention = False
    log_event(db, conv.tenant, conv.awb, conv.id, "ops", "closed_by_ops", {"by": user, "outcome": outcome})
    db.commit()


def tenant_for_key(key: str) -> str:
    return tenant_of(key)
