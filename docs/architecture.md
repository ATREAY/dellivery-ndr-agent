# Architecture

```
                 Dellivery TMS sandbox (30 req/min per key, random 500s, lost write responses)
                   ▲  writes + Idempotency-Key          │  GET /v1/ndr (paginated)   ▲ webhook ndr.created
                   │  read-back to verify               ▼                            │ (hint only)
┌──────────────────┴─────────────────────────────────────────────────────────────────┴──────────┐
│ FastAPI app (one process)                                                                       │
│                                                                                                 │
│  tms.py         TMSClient: token bucket per API key, retries + jitter, Retry-After, pagination │
│  ingest.py      poller thread (low priority) + webhook  ──►  upsert shipment (dedupe ndr_id)   │
│                                                                    │                            │
│  agent.py       start_conversation() / handle_message()  ◄─────────┘                            │
│                 ├ pre-checks: opted-out · takeover · STOP · abuse · wants human                │
│                 ├ nlu.py (rules, 4 languages)  →  llm.py fallback (masked, classify only)     │
│                 ├ validation: dates.py window/Sunday · pincode via TMS · brand rules           │
│                 ├ confirm-then-write state machine (collect → confirm → writing → done)        │
│                 └ templates.py replies (en / Hinglish / Hindi / Tamil) → safety.py filter      │
│  writeback.py   outbox: pending row → POST with key → lost response? read back → confirm       │
│  timeline.py    per-shipment event log (masked)                                                 │
│  jobs thread    one reminder → hand to ops · retry pending outbox rows                          │
│                                                                                                 │
│  Channels (all call the same handle_message):                                                  │
│    /api/eval/conversations[/{id}/messages]   (sync: returns after the TMS write finishes)      │
│    /chat/{token}                             (WhatsApp-style web chat)                          │
│    /console + /api/ops/*                     (login; list, transcript, timeline, takeover,     │
│                                               metrics, TMS health, "create test NDR")          │
└─────────────────────────────────────────────┬───────────────────────────────────────────────────┘
                                              ▼
                         Postgres (Neon free tier) · SQLite locally
      shipments · conversations · messages · events (timeline) · writebacks (outbox) · opt_outs
```

## One customer message, end to end
1. `POST /api/eval/conversations/{id}/messages {"text"}` → `agent.handle_message` takes the per-conversation lock.
2. Store the message; append `message_in` to the timeline (masked).
3. Pre-checks: opted out → `[]`. Human takeover → `[]`, flag for ops. STOP → opt-out write + one confirmation. Abuse → polite close. Wants human → hand off.
4. `nlu.parse` extracts language, intents, date, slot, address and pincode. If nothing matches and an LLM is configured, `llm.classify` gets the **masked** text and returns one of a fixed set of intents.
5. State machine:
   - **collect:** fill the draft (day, slot, or address pieces), validating each piece.
   - **confirm:** read back exactly what will be written.
   - **"yes"** → `writeback.perform`.
6. Outbox: `pending` row committed, then POST with `Idempotency-Key`. If there's no response, GET the shipment to check whether the write applied. Then `confirmed`, `failed` (business error, with the reason) or `pending` (retried by the worker).
7. Reply chosen from templates in the customer's script, checked by `safety.violates`, stored, and returned.

## Data model
| Table | Purpose |
|---|---|
| `shipments` | NDR snapshot per `(tenant, ndr_id)`. Tenant = hash of the TMS key, so eval keys never mix |
| `conversations` | Status (`active`, `human`, `handed_to_ops`, `closed`, `opted_out`), stage, draft, pending action, outcome, LLM tokens and cost |
| `messages` | Customer, agent and ops messages |
| `events` | Timeline: ingest, messages, intents, date and pincode rejections, writes (pending, no response, verified, confirmed, rejected), takeover, reminders, hand-offs |
| `writebacks` | The outbox. `idem_key` is unique |
| `opt_outs` | STOP list (per shipment by default, per phone configurable) |

## Deployment
One Docker container (single uvicorn worker, because locks are in-process) and one Postgres. Hosted on Hugging Face Spaces (Docker, free) with Neon Postgres (free). Every component is open source or free tier, and the LLM is optional.
