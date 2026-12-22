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
│    /call/{token}                             (voice call: browser speech in/out, bonus)        │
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
| `events` | Timeline: ingest, messages, intents, date and pincode rejections, writes (pending, no response, verified, confirmed, rejected), takeover, reminders, hand-offs, voice calls (placed, answered, turns) |
| `writebacks` | The outbox. `idem_key` is unique |
| `opt_outs` | STOP list (per shipment by default, per phone configurable) |

## Deployment
One Docker container (single uvicorn worker, because locks are in-process) and one Postgres. Hosted on Render (free Docker web service, Singapore) with Neon Postgres (free, Singapore). A GitHub Actions cron and an UptimeRobot monitor ping `/health` so the free instance does not sleep. Every component is open source or free tier, and the LLM is optional.

## Trade-offs
Short version below; the full reasoning is in [docs/decisions.md](docs/decisions.md).

| Decision | Chosen | Alternative | Why |
|---|---|---|---|
| Understanding messages | Rules first (regex + templates per language), LLM only as a masked fallback classifier | LLM reads and writes every turn | Deterministic, free, testable; the kick-off call asked for no customer phone numbers going to AI services. Cost: new phrasings need new rules, measured with a blind held-out set |
| Writing replies | Fixed templates in 4 languages | LLM-generated text | A template cannot promise a refund or leak PII; the safety filter is a second check |
| Before any TMS write | Read back the exact change and wait for an explicit yes | Write as soon as intent is clear | A wrong reschedule costs a failed attempt and a customer call; one extra message is cheap |
| Idempotency | Outbox row + `Idempotency-Key`; one key per NDR for re-attempts; read the shipment back after a lost response | Retry blindly | The sandbox double-books without a key and sometimes loses the response to a write that succeeded |
| Rate limit | Token bucket per API key at 25/min (5 under the TMS's 30), poller only uses spare tokens | Global limiter | Each eval request may bring its own key; customer replies must not wait behind polling |
| Slow TMS during a live reply | 20 s budget per request; after that the write stays in the outbox and the customer is told it is in progress | Wait for Retry-After (up to ~51 s) | The eval hooks are synchronous and a client would time out |
| Ingestion | Poll every 2 min + webhook as a hint, dedupe by `ndr_id` | Webhook only | Webhooks can be missed; polling is the source of truth |
| Process model | One process, one worker, in-process locks and threads | Queue + workers (Celery/Redis) | Fewer moving parts on a free host; the load is a few hundred NDRs a day. Scaling out would need DB row locks instead of thread locks |
| STOP scope | Per shipment by default, per phone configurable | Always per phone | Every sandbox NDR shares one phone number; per phone is the likely production choice, left as an open question for Legal |
| Storage | Postgres (Neon), SQLite locally | SQLite in production | Free hosts have ephemeral disks |
| Voice call (bonus) | Simulated in the browser: speech synthesis speaks the template, speech recognition turns the answer into text for the same `handle_message` | Real calls via Twilio or Exotel | Free and testable live; telephony costs money and a trial can only call verified numbers. Swapping in a provider means replacing only the speech in/out, not the agent. On speakers the mic hears the bot, so the page mutes the mic while speaking, waits for a pause before sending, and drops echoes |
