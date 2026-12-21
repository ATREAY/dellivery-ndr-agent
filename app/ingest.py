"""NDR ingestion: poll the paginated feed (the webhook drops events, per the TMS team) and accept
webhooks for speed. Both paths dedupe on (tenant, ndr_id) and share one function."""
import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import select

from . import agent
from .config import settings
from .db import Conversation, OptOut, PollState, SessionLocal, as_utc, utcnow
from .tms import TMSError, tenant_of

log = logging.getLogger("ingest")


def ingest_ndr(db, ndr: dict, api_key: str, source: str, force_contact: bool = False) -> dict:
    tenant = tenant_of(api_key)
    ship, created = agent.upsert_shipment(db, ndr, tenant)
    has_conv = db.execute(select(Conversation.id).where(Conversation.shipment_id == ship.id)).first()
    result = {"awb": ship.awb, "new": created, "contacted": False, "conversation_id": has_conv[0] if has_conv else None}
    if has_conv:
        db.commit()
        return result
    fresh = ship.attempted_at and utcnow() - as_utc(ship.attempted_at) <= timedelta(hours=settings.auto_contact_max_age_h)
    if (fresh or force_contact) and not db.get(OptOut, agent.optout_key(ship)):
        conv, _ = agent.start_conversation(db, ship, None if api_key == settings.tms_api_key else api_key, source)
        result.update(contacted=True, conversation_id=conv.id)
    db.commit()
    return result


def poll_once(api_key: str | None = None) -> dict:
    key = api_key or settings.tms_api_key
    stats = {"seen": 0, "new": 0, "contacted": 0, "error": None}
    db = SessionLocal()
    try:
        client = agent.client_factory(key)
        for ndr in client.iter_ndrs(status="open", low_priority=True):
            stats["seen"] += 1
            r = ingest_ndr(db, ndr, key, "poller")
            stats["new"] += r["new"]
            stats["contacted"] += r["contacted"]
    except TMSError as e:
        stats["error"] = str(e)  # next poll resumes; dedupe makes re-reading pages harmless
    finally:
        st = db.get(PollState, tenant_of(key)) or PollState(tenant=tenant_of(key))
        st.last_run, st.detail = utcnow(), stats
        db.merge(st)
        db.commit()
        db.close()
    log.info("poll done: %s", stats)
    return stats


def _poller_loop() -> None:
    while True:
        try:
            poll_once()
        except Exception:  # never let the thread die
            log.exception("poller crashed; retrying next interval")
        time.sleep(settings.poll_interval_s)


def _jobs_loop() -> None:
    while True:
        db = SessionLocal()
        try:
            agent.run_reminders(db)
            agent.run_pending_writes(db)
        except Exception:
            log.exception("jobs loop error")
            db.rollback()
        finally:
            db.close()
        time.sleep(20)


def start_background() -> None:
    if settings.enable_jobs:
        threading.Thread(target=_jobs_loop, name="jobs", daemon=True).start()
    if settings.enable_poller and settings.tms_api_key:
        threading.Thread(target=_poller_loop, name="poller", daemon=True).start()
        if settings.public_url:
            def _register():
                try:
                    agent.client_factory(settings.tms_api_key).register_webhook(f"{settings.public_url}/api/webhooks/tms")
                    log.info("webhook registered")
                except TMSError as e:
                    log.warning("webhook registration failed: %s", e)
            threading.Thread(target=_register, daemon=True).start()
