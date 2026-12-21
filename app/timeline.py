from .db import Event
from .pii import mask


def log_event(db, tenant: str, awb: str, conversation_id: str | None, actor: str, type_: str,
              detail: dict | None = None) -> Event:
    """Append to the per-shipment timeline. Free text in `detail` is PII-masked before storage,
    except fields we must keep exact (the write payload the ops desk needs to audit)."""
    clean = {}
    for k, v in (detail or {}).items():
        clean[k] = mask(v) if isinstance(v, str) and k not in ("payload_line1", "idem_key") else v
    ev = Event(tenant=tenant, awb=awb, conversation_id=conversation_id, actor=actor, type=type_, detail=clean)
    db.add(ev)
    db.flush()
    return ev
