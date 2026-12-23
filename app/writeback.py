"""Idempotent write-back to the TMS through an outbox table.

Flow for every write:
 1. Derive a deterministic idempotency key. For a re-attempt the key is per NDR and deliberately
    ignores the date/slot: one NDR can get at most one re-attempt, so even a buggy second
    request with a different date is deduped by the TMS instead of double-booking the courier.
    Other actions (address, payment mode, RTO, opt-out) set a value, so the payload is in the key.
 2. If the outbox already has this key confirmed -> return it, no TMS call.
 3. Commit a `pending` row BEFORE calling the TMS (so a crash mid-call is recoverable).
 4. POST with the Idempotency-Key header. The client retries 5xx/timeouts with the SAME key.
 5. If we still have no response, the write may have succeeded ("lost response"). Read the
    shipment and check whether the change is there. Yes -> confirmed. No -> stays pending and
    the background worker retries later with the same key. Never a second key, never a double.
"""
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .db import Shipment, Writeback, as_utc, utcnow
from .timeline import log_event
from .tms import TMSBusinessError, TMSClient, TMSError, TMSUnavailable

log = logging.getLogger("writeback")

# Re-attempt and RTO are mutually exclusive outcomes for one NDR.
CONFLICTS = {"reattempt": {"rto"}, "rto": {"reattempt"}, "address": {"rto"}, "payment_mode": {"rto"}}


def idem_key_for(tenant: str, awb: str, ndr_id: str, action: str, payload: dict) -> str:
    if action == "reattempt":
        material = f"{tenant}|{awb}|{ndr_id}|reattempt"
    else:
        material = f"{tenant}|{awb}|{ndr_id}|{action}|{json.dumps(payload, sort_keys=True)}"
    return "dlv-" + hashlib.sha256(material.encode()).hexdigest()[:32]


def applied(action: str, payload: dict, shipment: dict, since: datetime | None) -> bool:
    """Does the TMS shipment already reflect this write?"""
    if action == "reattempt":
        na = shipment.get("next_attempt") or {}
        if na.get("date") != payload["date"] or na.get("slot") != payload["slot"]:
            return False
        if since is None:
            return True
        # make sure it was scheduled after we created the outbox row (not an older reschedule)
        for ev in shipment.get("timeline") or []:
            if ev.get("event") == "REATTEMPT_SCHEDULED":
                try:
                    at = datetime.fromisoformat(ev["at"].replace("Z", "+00:00"))
                except (KeyError, ValueError):
                    continue
                if at >= since - timedelta(seconds=120):
                    return True
        return False
    if action == "address":
        a = shipment.get("address") or {}
        return a.get("pincode") == payload["pincode"] and a.get("line1") == payload["line1"]
    if action == "payment_mode":
        return str(shipment.get("payment_mode", "")).upper().startswith("PREPAID")
    if action == "rto":
        return shipment.get("status") == "RTO_CONFIRMED"
    if action == "opt_out":
        return bool(shipment.get("opted_out"))
    return False


def response_matches(action: str, payload: dict, resp: dict) -> bool:
    """A 200 on a re-used key returns the FIRST request's result. Detect a mismatch."""
    if action == "reattempt":
        na = resp.get("next_attempt") or {}
        return na.get("date") == payload["date"] and na.get("slot") == payload["slot"]
    return True


class WriteResult(dict):
    @property
    def ok(self) -> bool:
        return self.get("status") == "confirmed"


def perform(db, client: TMSClient, *, tenant: str, awb: str, ndr_id: str, conversation_id: str | None,
            action: str, payload: dict) -> WriteResult:
    key = idem_key_for(tenant, awb, ndr_id, action, payload)
    row = db.execute(select(Writeback).where(Writeback.idem_key == key)).scalar_one_or_none()
    if row and row.status == "confirmed":
        log_event(db, tenant, awb, conversation_id, "system", "writeback_deduped",
                  {"action": action, "idem_key": key, "note": "already confirmed, no TMS call"})
        return WriteResult(status="confirmed", response=row.response, deduped=True, row_id=row.id)
    if row and row.status in ("conflict",):
        return WriteResult(status="conflict", error=row.last_error, row_id=row.id)

    blocking = CONFLICTS.get(action, set())
    if blocking:
        other = db.execute(select(Writeback).where(
            Writeback.tenant == tenant, Writeback.awb == awb, Writeback.action.in_(blocking),
            Writeback.status == "confirmed")).scalars().first()
        if other:
            log_event(db, tenant, awb, conversation_id, "system", "writeback_blocked",
                      {"action": action, "reason": f"{other.action} already confirmed"})
            db.commit()
            return WriteResult(status="conflict", error=f"{other.action} already confirmed")

    if row is None:
        row = Writeback(tenant=tenant, awb=awb, conversation_id=conversation_id, action=action,
                        payload=payload, idem_key=key, status="pending")
        db.add(row)
        log_event(db, tenant, awb, conversation_id, "system", "writeback_pending",
                  {"action": action, "payload": _audit(action, payload), "idem_key": key})
        db.commit()  # outbox row is durable before the network call
    return attempt(db, client, row)


def attempt(db, client: TMSClient, row: Writeback) -> WriteResult:
    """One (internally retried) attempt to land an outbox row. Safe to call repeatedly."""
    since = as_utc(row.created_at)
    # If a previous attempt was ambiguous, look before we leap.
    if row.attempts > 0:
        try:
            ship = client.get_shipment(row.awb)
            if applied(row.action, row.payload, ship, since):
                return _confirm(db, row, ship, "verified_by_read")
        except TMSError:
            pass
    row.attempts += 1
    row.updated_at = utcnow()
    try:
        resp = client.write(row.action, row.awb, row.payload, row.idem_key)
    except TMSBusinessError as e:
        row.status = "failed"
        row.last_error = f"{e.code}: {e}"
        log_event(db, row.tenant, row.awb, row.conversation_id, "tms", "writeback_rejected",
                  {"action": row.action, "code": e.code, "message": str(e)})
        db.commit()
        return WriteResult(status="failed", code=e.code, error=str(e), row_id=row.id)
    except TMSUnavailable as e:
        log_event(db, row.tenant, row.awb, row.conversation_id, "tms", "writeback_no_response",
                  {"action": row.action, "error": str(e), "attempt": row.attempts})
        # Lost response? Read back the shipment.
        try:
            ship = client.get_shipment(row.awb)
            if applied(row.action, row.payload, ship, since):
                return _confirm(db, row, ship, "lost_response_verified")
        except TMSError:
            pass
        row.last_error = str(e)
        db.commit()
        return WriteResult(status="pending", error=str(e), row_id=row.id)

    if not response_matches(row.action, row.payload, resp):
        row.status = "conflict"
        row.last_error = "TMS returned a different existing re-attempt for this NDR"
        row.response = resp
        log_event(db, row.tenant, row.awb, row.conversation_id, "tms", "writeback_conflict",
                  {"action": row.action, "tms_next_attempt": resp.get("next_attempt")})
        db.commit()
        return WriteResult(status="conflict", error=row.last_error, response=resp, row_id=row.id)
    return _confirm(db, row, resp, "tms_ack")


def _confirm(db, row: Writeback, resp: dict, how: str) -> WriteResult:
    row.status = "confirmed"
    row.response = _slim(resp)
    row.updated_at = utcnow()
    log_event(db, row.tenant, row.awb, row.conversation_id, "tms", "writeback_confirmed",
              {"action": row.action, "how": how, "attempts": row.attempts,
               "tms_status": resp.get("status")})
    _sync_shipment(db, row)
    db.commit()
    return WriteResult(status="confirmed", response=row.response, how=how, row_id=row.id)


def _sync_shipment(db, row: Writeback) -> None:
    """Keep our shipment snapshot in step with what the TMS now holds, so the console shows the
    corrected address or the prepaid switch rather than the original NDR values."""
    if row.action not in ("address", "payment_mode"):
        return
    for ship in db.execute(select(Shipment).where(Shipment.tenant == row.tenant, Shipment.awb == row.awb)).scalars():
        if row.action == "address":
            ship.address = {**(ship.address or {}), **{k: v for k, v in (row.payload or {}).items() if v}}
        else:
            ship.payment_mode = (row.response or {}).get("payment_mode") or str((row.payload or {}).get("mode") or "prepaid").upper()


def _slim(resp: dict) -> dict:
    return {k: resp.get(k) for k in ("status", "next_attempt", "payment_mode", "payment_link", "opted_out") if k in resp}


def _audit(action: str, payload: dict) -> dict:
    if action == "address":  # keep the pincode for audit, drop the house line from the timeline
        return {"pincode": payload.get("pincode"), "landmark": payload.get("landmark")}
    return payload


def pending_rows(db, older_than_s: int = 20, max_attempts: int = 8) -> list[Writeback]:
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=older_than_s)
    rows = db.execute(select(Writeback).where(Writeback.status == "pending")).scalars().all()
    return [r for r in rows if as_utc(r.updated_at) <= cutoff and r.attempts < max_attempts]
