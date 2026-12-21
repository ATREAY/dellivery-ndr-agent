"""Database models. SQLite locally, Postgres in production (DATABASE_URL)."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint, create_engine, event)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from .config import settings


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex[:16]


Base = declarative_base()


class Shipment(Base):
    """One NDR as read from the TMS. `tenant` is a hash of the TMS key it came from."""
    __tablename__ = "shipments"
    id = Column(String, primary_key=True, default=new_id)
    tenant = Column(String, nullable=False, index=True)
    awb = Column(String, nullable=False, index=True)
    ndr_id = Column(String, nullable=False)
    brand = Column(String)
    reason_code = Column(String)
    courier_remark = Column(String)
    attempt_no = Column(Integer)
    attempted_at = Column(DateTime(timezone=True))
    payment_mode = Column(String)
    cod_amount = Column(Float)
    customer_name = Column(String)
    customer_phone = Column(String)
    preferred_language = Column(String)
    address = Column(JSON)
    items = Column(JSON)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("tenant", "ndr_id", name="uq_tenant_ndr"),)


class Conversation(Base):
    __tablename__ = "conversations"
    id = Column(String, primary_key=True, default=new_id)
    shipment_id = Column(String, ForeignKey("shipments.id"), nullable=False)
    tenant = Column(String, nullable=False, index=True)
    awb = Column(String, nullable=False, index=True)
    tms_key = Column(String)  # only for eval tenants; poller conversations use settings.tms_api_key
    chat_token = Column(String, unique=True, default=lambda: uuid.uuid4().hex)
    source = Column(String, default="poller")  # poller | eval | demo
    # active | awaiting_confirm | human | closed | opted_out | handed_to_ops
    status = Column(String, default="active", index=True)
    stage = Column(String, default="collect")  # collect | confirm | done
    language = Column(String, default="en")
    pending = Column(JSON)  # the action waiting for the customer's "yes"
    draft = Column(JSON)  # partially collected slots (address pieces, date, slot)
    outcome = Column(String, index=True)
    outcome_detail = Column(JSON)
    human_takeover = Column(Boolean, default=False)
    needs_attention = Column(Boolean, default=False)
    unclear_count = Column(Integer, default=0)
    reminders_sent = Column(Integer, default=0)
    closed_notice_sent = Column(Boolean, default=False)
    started_at = Column(DateTime(timezone=True), default=utcnow)
    last_agent_at = Column(DateTime(timezone=True))
    last_customer_at = Column(DateTime(timezone=True))
    reminder_at = Column(DateTime(timezone=True))
    closed_at = Column(DateTime(timezone=True))
    llm_calls = Column(Integer, default=0)
    llm_tokens_in = Column(Integer, default=0)
    llm_tokens_out = Column(Integer, default=0)
    llm_cost_inr = Column(Float, default=0.0)
    shipment = relationship("Shipment")


class Message(Base):
    __tablename__ = "messages"
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String, ForeignKey("conversations.id"), index=True, nullable=False)
    role = Column(String, nullable=False)  # customer | agent | ops | system
    text = Column(Text, nullable=False)
    at = Column(DateTime(timezone=True), default=utcnow)


class Event(Base):
    """Per-shipment timeline: every ingest, message, decision and TMS call."""
    __tablename__ = "events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant = Column(String, index=True)
    awb = Column(String, index=True)
    conversation_id = Column(String, index=True)
    actor = Column(String)  # system | agent | customer | ops | tms
    type = Column(String)
    detail = Column(JSON)
    at = Column(DateTime(timezone=True), default=utcnow)


class Writeback(Base):
    """Outbox row for every TMS write. idem_key is unique: the same intent is never sent twice
    under different keys, and the key is also sent as the TMS Idempotency-Key header."""
    __tablename__ = "writebacks"
    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant = Column(String, index=True)
    awb = Column(String, index=True)
    conversation_id = Column(String, index=True)
    action = Column(String)  # reattempt | address | payment_mode | rto | opt_out
    payload = Column(JSON)
    idem_key = Column(String, unique=True, nullable=False)
    status = Column(String, default="pending", index=True)  # pending | confirmed | failed | conflict
    attempts = Column(Integer, default=0)
    last_error = Column(String)
    response = Column(JSON)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow)


class OptOut(Base):
    """STOP is per customer (hashed phone), not per conversation: no new NDR re-contacts them."""
    __tablename__ = "opt_outs"
    phone_hash = Column(String, primary_key=True)
    at = Column(DateTime(timezone=True), default=utcnow)


class PollState(Base):
    __tablename__ = "poll_state"
    tenant = Column(String, primary_key=True)
    last_run = Column(DateTime(timezone=True))
    detail = Column(JSON)


_url = settings.database_url
if _url.startswith("postgres://"):
    _url = _url.replace("postgres://", "postgresql+psycopg://", 1)
elif _url.startswith("postgresql://"):
    _url = _url.replace("postgresql://", "postgresql+psycopg://", 1)

_kwargs = {"pool_pre_ping": True}
if _url.startswith("sqlite"):
    _kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
engine = create_engine(_url, **_kwargs)

if _url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - trivial
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def init_db() -> None:
    Base.metadata.create_all(engine)


def as_utc(dt):
    """SQLite drops tzinfo; normalise so comparisons work on both databases."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
