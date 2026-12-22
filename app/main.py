import hmac
import logging
import os
import statistics
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from starlette.middleware.sessions import SessionMiddleware

from . import agent, ingest
from .config import settings
from .db import Conversation, Event, Message, PollState, SessionLocal, Shipment, Writeback, as_utc, init_db, utcnow
from .pii import mask_phone_display, setup_logging
from .tms import STATS, TMSBusinessError, TMSError, tenant_of

log = logging.getLogger("app")

STATIC = os.path.join(os.path.dirname(__file__), "static")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    init_db()
    ingest.start_background()
    yield


app = FastAPI(title="Dellivery NDR rescue agent", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret, same_site="lax", https_only=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def require_ops(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "login required")
    return user


# ---- health ------------------------------------------------------------------------------------------
@app.api_route("/health", methods=["GET", "HEAD"])
def health(db=Depends(get_db)):
    db.execute(select(1))
    return {"ok": True, "eval_hooks": settings.enable_eval_hooks, "llm": settings.llm_enabled,
            "commit": os.environ.get("RENDER_GIT_COMMIT", "")[:7] or None}


@app.api_route("/", methods=["GET", "HEAD"])
def root():
    return RedirectResponse("/console")


# ---- eval hooks (exact paths from the brief) ------------------------------------------------------------
class EvalStart(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessage(BaseModel):
    text: str = Field(default="")


def _eval_enabled():
    if not settings.enable_eval_hooks:
        raise HTTPException(404, "eval hooks disabled")


@app.post("/api/eval/conversations", dependencies=[Depends(_eval_enabled)])
def eval_start(body: EvalStart, db=Depends(get_db)):
    import time
    from .tms import request_deadline
    client = agent.client_factory(body.tms_api_key)
    request_deadline.set(time.monotonic() + settings.live_budget_s)
    try:
        ndr = client.get_ndr(body.awb)
    except TMSBusinessError as e:
        raise HTTPException(e.status if e.status in (401, 403, 404) else 400, str(e))
    except TMSError as e:
        raise HTTPException(503, f"TMS unavailable: {e}")
    if not ndr:
        raise HTTPException(404, f"no NDR found for awb {body.awb}")
    ship, _ = agent.upsert_shipment(db, ndr, tenant_of(body.tms_api_key))
    conv, msgs = agent.start_conversation(db, ship, body.tms_api_key, "eval")
    return {"conversation_id": conv.id, "messages": [{"text": m} for m in msgs]}


@app.post("/api/eval/conversations/{conv_id}/messages", dependencies=[Depends(_eval_enabled)])
def eval_message(conv_id: str, body: EvalMessage, db=Depends(get_db)):
    try:
        replies = agent.handle_message(db, conv_id, body.text)
    except KeyError:
        raise HTTPException(404, "conversation not found")
    return {"messages": [{"text": r} for r in replies]}


@app.get("/api/eval/conversations/{conv_id}", dependencies=[Depends(_eval_enabled)])
def eval_state(conv_id: str, db=Depends(get_db)):
    conv = db.get(Conversation, conv_id)
    if not conv:
        raise HTTPException(404, "conversation not found")
    return {"conversation_id": conv.id, "awb": conv.awb, "status": conv.status, "stage": conv.stage,
            "outcome": conv.outcome, "language": conv.language, "reminders_sent": conv.reminders_sent}


class Advance(BaseModel):
    minutes: float = 0


@app.post("/api/eval/conversations/{conv_id}/advance", dependencies=[Depends(_eval_enabled)])
def eval_advance(conv_id: str, body: Advance, db=Depends(get_db)):
    """Simulate silence: run the reminder/hand-off job as if `minutes` had passed."""
    conv = db.get(Conversation, conv_id)
    if not conv:
        raise HTTPException(404, "conversation not found")
    before = db.query(Message).filter(Message.conversation_id == conv_id).count()
    agent.run_reminders(db, utcnow() + timedelta(minutes=body.minutes), only_conv=conv_id)
    msgs = db.query(Message).filter(Message.conversation_id == conv_id).order_by(Message.id).all()[before:]
    db.refresh(conv)
    return {"status": conv.status, "outcome": conv.outcome, "messages": [{"text": m.text} for m in msgs]}


# ---- TMS webhook -------------------------------------------------------------------------------------------
@app.post("/api/webhooks/tms")
async def tms_webhook(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        payload = {}
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    awb = (data or {}).get("awb")
    if not awb or not settings.tms_api_key:
        return {"ok": True, "ignored": True}

    def work():
        db = SessionLocal()
        try:  # re-read from the TMS: the webhook body is a hint, the feed is the source of truth
            ndr = agent.client_factory(settings.tms_api_key).get_ndr(awb)
            if ndr:
                ingest.ingest_ndr(db, ndr, settings.tms_api_key, "webhook")
        except TMSError:
            pass  # the poller will pick it up
        finally:
            db.close()

    import threading
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}


# ---- customer web chat (WhatsApp-style) ---------------------------------------------------------------------
@app.get("/chat/{token}")
def chat_page(token: str):
    return FileResponse(os.path.join(STATIC, "chat.html"))


def _conv_by_token(db, token: str) -> Conversation:
    conv = db.execute(select(Conversation).where(Conversation.chat_token == token)).scalar_one_or_none()
    if not conv:
        raise HTTPException(404, "chat not found")
    return conv


@app.get("/api/chat/{token}")
def chat_messages(token: str, after: int = 0, db=Depends(get_db)):
    conv = _conv_by_token(db, token)
    ship = db.get(Shipment, conv.shipment_id)
    msgs = db.query(Message).filter(Message.conversation_id == conv.id, Message.id > after,
                                    Message.role != "system").order_by(Message.id).all()
    return {"brand": ship.brand, "awb": ship.awb, "status": conv.status,
            "messages": [{"id": m.id, "role": m.role, "text": m.text, "at": m.at.isoformat()} for m in msgs]}


@app.post("/api/chat/{token}")
def chat_send(token: str, body: EvalMessage, db=Depends(get_db)):
    conv = _conv_by_token(db, token)
    agent.handle_message(db, conv.id, body.text)
    return {"ok": True}


# ---- voice call (bonus): browser speech in and out, same agent behind it -------------------------------------
@app.get("/call/{token}")
def call_page(token: str):
    return FileResponse(os.path.join(STATIC, "call.html"))


@app.post("/api/call/{token}/start")
def call_start(token: str, db=Depends(get_db)):
    conv = _conv_by_token(db, token)
    ship = db.get(Shipment, conv.shipment_id)
    r = agent.voice_call_start(db, conv.id)
    if not r["ok"]:
        raise HTTPException(409, "customer opted out: no calls")
    return {**r, "brand": ship.brand, "awb": ship.awb}


@app.post("/api/call/{token}/say")
def call_say(token: str, body: EvalMessage, db=Depends(get_db)):
    conv = _conv_by_token(db, token)
    agent.log_event(db, conv.tenant, conv.awb, conv.id, "customer", "voice_call_turn", {"chars": len(body.text)})
    db.commit()
    replies = agent.handle_message(db, conv.id, body.text)
    db.refresh(conv)
    return {"messages": [{"text": r} for r in replies], "status": conv.status, "language": conv.language}


# ---- ops console ---------------------------------------------------------------------------------------------
@app.get("/login")
def login_page():
    return FileResponse(os.path.join(STATIC, "login.html"))


class Login(BaseModel):
    username: str
    password: str


@app.post("/api/login")
def login(body: Login, request: Request):
    if hmac.compare_digest(body.username, settings.ops_user) and hmac.compare_digest(body.password, settings.ops_password):
        request.session["user"] = body.username
        return {"ok": True}
    raise HTTPException(401, "wrong username or password")


@app.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.get("/console")
def console(request: Request):
    if not request.session.get("user"):
        return RedirectResponse("/login")
    return FileResponse(os.path.join(STATIC, "console.html"))


def _conv_row(c: Conversation, s: Shipment) -> dict:
    return {"id": c.id, "awb": c.awb, "brand": s.brand, "reason": s.reason_code, "language": c.language,
            "status": c.status, "stage": c.stage, "outcome": c.outcome, "source": c.source,
            "needs_attention": c.needs_attention, "human": c.human_takeover, "customer": s.customer_name,
            "city": (s.address or {}).get("city"), "started_at": _iso(c.started_at), "closed_at": _iso(c.closed_at),
            "last_customer_at": _iso(c.last_customer_at), "chat_token": c.chat_token}


def _iso(dt):
    return as_utc(dt).isoformat() if dt else None


@app.get("/api/ops/conversations")
def ops_list(status: str = "", reason: str = "", language: str = "", outcome: str = "", source: str = "",
             attention: bool = False, q: str = "", limit: int = 300, user=Depends(require_ops), db=Depends(get_db)):
    stmt = select(Conversation, Shipment).join(Shipment, Shipment.id == Conversation.shipment_id)
    if status:
        stmt = stmt.where(Conversation.status == status)
    if reason:
        stmt = stmt.where(Shipment.reason_code == reason)
    if language:
        stmt = stmt.where(Conversation.language == language)
    if outcome:
        stmt = stmt.where(Conversation.outcome == outcome) if outcome != "open" else stmt.where(Conversation.outcome.is_(None))
    if source:
        stmt = stmt.where(Conversation.source == source)
    if attention:
        stmt = stmt.where(Conversation.needs_attention.is_(True))
    if q:
        stmt = stmt.where(Conversation.awb.ilike(f"%{q.strip()}%"))
    rows = db.execute(stmt.order_by(Conversation.started_at.desc()).limit(min(limit, 1000))).all()
    return {"items": [_conv_row(c, s) for c, s in rows]}


@app.get("/api/ops/conversations/{conv_id}")
def ops_detail(conv_id: str, user=Depends(require_ops), db=Depends(get_db)):
    conv = db.get(Conversation, conv_id)
    if not conv:
        raise HTTPException(404)
    s = db.get(Shipment, conv.shipment_id)
    msgs = db.query(Message).filter(Message.conversation_id == conv.id).order_by(Message.id).all()
    events = db.query(Event).filter(Event.tenant == conv.tenant, Event.awb == conv.awb).order_by(Event.id).all()
    wbs = db.query(Writeback).filter(Writeback.tenant == conv.tenant, Writeback.awb == conv.awb).order_by(Writeback.id).all()
    return {
        "conversation": {**_conv_row(conv, s), "pending": conv.pending, "draft": conv.draft,
                         "outcome_detail": conv.outcome_detail, "reminders_sent": conv.reminders_sent,
                         "llm_calls": conv.llm_calls, "llm_cost_inr": conv.llm_cost_inr},
        "shipment": {"awb": s.awb, "ndr_id": s.ndr_id, "brand": s.brand, "reason": s.reason_code,
                     "remark": s.courier_remark, "attempt_no": s.attempt_no, "attempted_at": _iso(s.attempted_at),
                     "cod_amount": s.cod_amount, "payment_mode": s.payment_mode, "customer": s.customer_name,
                     "phone": mask_phone_display(s.customer_phone), "address": s.address, "items": s.items,
                     "preferred_language": s.preferred_language},
        "messages": [{"id": m.id, "role": m.role, "text": m.text, "at": _iso(m.at)} for m in msgs],
        "timeline": [{"at": _iso(e.at), "actor": e.actor, "type": e.type, "detail": e.detail,
                      "conversation_id": e.conversation_id} for e in events],
        "writebacks": [{"action": w.action, "status": w.status, "attempts": w.attempts, "idem_key": w.idem_key,
                        "last_error": w.last_error, "payload": w.payload if w.action != "address" else
                        {k: w.payload.get(k) for k in ("landmark", "pincode", "city")}} for w in wbs],
    }


class OpsText(BaseModel):
    text: str


class OpsClose(BaseModel):
    outcome: str = "closed_by_ops"


def _conv_or_404(db, conv_id) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if not conv:
        raise HTTPException(404)
    return conv


@app.post("/api/ops/conversations/{conv_id}/takeover")
def ops_takeover(conv_id: str, user=Depends(require_ops), db=Depends(get_db)):
    with agent.conv_lock(conv_id):
        agent.takeover(db, _conv_or_404(db, conv_id), user)
    return {"ok": True}


@app.post("/api/ops/conversations/{conv_id}/release")
def ops_release(conv_id: str, user=Depends(require_ops), db=Depends(get_db)):
    with agent.conv_lock(conv_id):
        agent.release(db, _conv_or_404(db, conv_id), user)
    return {"ok": True}


@app.post("/api/ops/conversations/{conv_id}/send")
def ops_send(conv_id: str, body: OpsText, user=Depends(require_ops), db=Depends(get_db)):
    if not body.text.strip():
        raise HTTPException(400, "empty message")
    with agent.conv_lock(conv_id):
        try:
            agent.ops_send(db, _conv_or_404(db, conv_id), body.text, user)
        except ValueError as e:
            raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/ops/conversations/{conv_id}/close")
def ops_close(conv_id: str, body: OpsClose, user=Depends(require_ops), db=Depends(get_db)):
    with agent.conv_lock(conv_id):
        agent.ops_close(db, _conv_or_404(db, conv_id), user, body.outcome)
    return {"ok": True}


@app.get("/api/ops/metrics")
def ops_metrics(user=Depends(require_ops), db=Depends(get_db)):
    convs = db.execute(select(Conversation, Shipment).join(Shipment, Shipment.id == Conversation.shipment_id)).all()
    contacted = [c for c, _ in convs if c.outcome != "opted_out_previously"]
    resolved = [c for c in contacted if c.outcome and c.outcome not in ("handed_to_ops", "no_response")]
    rescued = [c for c in contacted if c.outcome in agent.RESCUED]
    durations = [(as_utc(c.closed_at) - as_utc(c.started_at)).total_seconds() / 60 for c in resolved
                 if c.closed_at and c.started_at]
    llm_cost = sum(c.llm_cost_inr or 0 for c in contacted)
    outcomes = Counter(c.outcome or "open" for c in contacted)
    by_reason = Counter()
    by_reason_rescued = Counter()
    for c, s in convs:
        by_reason[s.reason_code] += 1
        by_reason_rescued[s.reason_code] += c.outcome in agent.RESCUED
    by_lang = Counter(c.language for c in contacted)
    total_ndrs = db.query(func.count(Shipment.id)).scalar()
    wb = Counter(w for (w,) in db.execute(select(Writeback.status)).all())
    polls = [{"tenant": p.tenant, "last_run": _iso(p.last_run), "detail": p.detail} for p in db.query(PollState).all()]
    return {
        "ndrs_ingested": total_ndrs,
        "backlog_not_contacted": total_ndrs - len({c.shipment_id for c, _ in convs}),
        "contacted": len(contacted),
        "resolved": len(resolved),
        "rescued": len(rescued),
        "rescued_pct": round(100 * len(rescued) / len(contacted), 1) if contacted else 0,
        "rto_confirmed": outcomes.get("rto_confirmed", 0),
        "opted_out": outcomes.get("opted_out", 0),
        "handed_to_ops": outcomes.get("handed_to_ops", 0) + outcomes.get("no_response", 0),
        "needs_attention": sum(1 for c in contacted if c.needs_attention),
        "human_active": sum(1 for c in contacted if c.human_takeover),
        "median_minutes_to_resolve": round(statistics.median(durations), 1) if durations else None,
        "avg_minutes_to_resolve": round(sum(durations) / len(durations), 1) if durations else None,
        "llm_cost_inr": round(llm_cost, 4),
        "cost_per_rescue_inr": round(llm_cost / len(rescued), 4) if rescued else 0,
        "est_rto_cost_avoided_inr": len(rescued) * 175,
        "outcomes": dict(outcomes),
        "by_reason": {k: {"total": v, "rescued": by_reason_rescued[k]} for k, v in by_reason.items()},
        "by_language": dict(by_lang),
        "tms": {**STATS.snapshot(), "outbox": dict(wb)},
        "polls": polls,
    }


class DemoNDR(BaseModel):
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    language: str | None = None
    customer_name: str = "Demo Customer"


@app.post("/api/ops/demo/ndr")
def ops_demo_ndr(body: DemoNDR, user=Depends(require_ops), db=Depends(get_db)):
    """Create a fresh NDR in the TMS sandbox and open a chat for it (for demos and walkthroughs)."""
    if not settings.tms_api_key:
        raise HTTPException(400, "TMS_API_KEY is not configured")
    try:
        ndr = agent.client_factory(settings.tms_api_key).create_sandbox_ndr(body.reason_code, body.language,
                                                                           body.customer_name)
    except TMSError as e:
        raise HTTPException(503, f"TMS error: {e}")
    r = ingest.ingest_ndr(db, ndr, settings.tms_api_key, "demo", force_contact=True)
    conv = db.get(Conversation, r["conversation_id"]) if r["conversation_id"] else None
    return {**r, "chat_url": f"/chat/{conv.chat_token}" if conv else None}


@app.post("/api/ops/poll-now")
def ops_poll_now(user=Depends(require_ops)):
    if not settings.tms_api_key:
        raise HTTPException(400, "TMS_API_KEY is not configured")
    import threading
    threading.Thread(target=ingest.poll_once, daemon=True).start()
    return {"ok": True, "note": "poll started in background (rate-limited, low priority)"}


@app.get("/api/ops/me")
def ops_me(user=Depends(require_ops)):
    return {"user": user, "llm": settings.llm_enabled, "poller": settings.enable_poller,
            "tms_configured": bool(settings.tms_api_key)}


@app.exception_handler(HTTPException)
async def http_exc(request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)


@app.exception_handler(Exception)
async def unexpected(request: Request, exc: Exception):
    """Database down or a bug: a short JSON error, never a stack trace (details go to the masked log)."""
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse({"error": "temporarily unavailable, please retry"}, status_code=503)
