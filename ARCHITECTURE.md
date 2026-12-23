# Architecture

One FastAPI service, one Postgres database, and an external TMS that is rate-limited and unreliable. Every channel (eval API, web chat, voice call, ops console) goes through the same `handle_message`, so the rules and the TMS writes behave the same everywhere.

## 1. System overview

```mermaid
flowchart TB
    subgraph L1["① Users"]
        direction TB
        CUST(["Customer<br/>en · Hinglish · hi · ta"])
        OPS(["Dellivery ops team"])
        JUDGE(["Eval harness / judges"])
    end

    subgraph L2["② Channel layer · FastAPI routes"]
        direction TB
        CHAT["/chat/{token}<br/>web chat"]
        CALL["/call/{token}<br/>voice call · bonus"]
        EVAL["/api/eval/*<br/>synchronous hooks"]
        CON["/console · /api/ops/*<br/>login · takeover · metrics"]
    end

    subgraph L3["③ Conversation core · agent.handle_message, one lock per conversation"]
        direction LR
        PRE["Pre-checks<br/>opt-out · takeover<br/>STOP · abuse · human"]
        NLU["Understand<br/>nlu.py rules, 4 languages<br/>LLM fallback, masked, optional"]
        VAL["Validate<br/>date window · Sunday<br/>pincode · brand rules"]
        SM["State machine<br/>collect → confirm → write"]
        TPL["Reply<br/>templates.py in customer's script<br/>safety.py: no refund promises"]
        PRE --> NLU --> VAL --> SM --> TPL
    end

    subgraph L4["④ Integration layer · the only code that talks to the TMS"]
        direction LR
        ING["ingest.py<br/>poller + webhook<br/>dedupe by ndr_id"]
        JOB["jobs thread<br/>reminder → voice call → ops<br/>retry pending writes"]
        WB["writeback.py · outbox<br/>Idempotency-Key + read-back"]
        TMS["tms.py · TMSClient<br/>token bucket per API key<br/>retries + jitter · pagination"]
        ING --> TMS
        WB --> TMS
        JOB --> WB
    end

    subgraph L5["⑤ Storage and external systems"]
        direction TB
        DB[("Neon Postgres<br/>shipments · conversations · messages<br/>events · writebacks · opt_outs")]
        EXT[["Dellivery TMS · external<br/>30 req/min · random 500s · lost responses<br/>webhook ndr.created → ingest"]]
    end

    L1 ==>|"HTTPS"| L2
    L2 ==>|"handle_message(conversation, text)"| L3
    L3 <==>|"writes after an explicit yes · new NDRs and reminders"| L4
    L3 & L4 ==>|"state · timeline (PII masked) · outbox"| L5
```

**Reading it left to right:**
- **Channels** only translate a request into `handle_message(conversation, text)`.
- **The core** decides what to say. The LLM never writes text or calls the TMS.
- **The integration layer** owns all TMS traffic: one rate limiter per API key, retries, and the outbox.
- **Postgres** holds everything, so a restart loses nothing.

## 2. One write when the TMS loses the response

```mermaid
sequenceDiagram
    autonumber
    actor C as Customer
    participant A as agent.handle_message
    participant W as writeback (outbox)
    participant DB as Postgres
    participant T as TMSClient
    participant X as TMS sandbox

    C->>A: "haan" (confirms Wed, evening)
    A->>W: perform(reattempt, payload)
    W->>DB: INSERT writebacks (idem_key UNIQUE, status=pending)
    W->>T: POST /v1/shipments/{awb}/reattempt + Idempotency-Key
    T->>X: request (waits for a token-bucket token)
    X--xT: write applied, but the response is lost (timeout / 500)
    T-->>W: no response
    W->>T: GET /v1/shipments/{awb} (read back)
    T->>X: GET
    X-->>T: timeline has REATTEMPT_SCHEDULED
    T-->>W: write already applied
    W->>DB: status = confirmed, event write_verified
    W-->>A: confirmed
    A-->>C: "Done! Booked for Wed, evening"
    Note over W,X: If the read-back shows nothing, retry with the SAME key.<br/>The TMS dedupes on it, so a second booking is impossible.
```

## 3. Conversation state machine

```mermaid
stateDiagram-v2
    direction LR
    [*] --> collect: new NDR
    collect --> collect: invalid piece
    collect --> confirm: all valid
    confirm --> collect: change
    confirm --> writing: "yes"
    writing --> writing: no response
    writing --> collect: rejected
    writing --> done: confirmed
    done --> [*]

    collect --> human: wants a person
    human --> collect: released
    collect --> handed_to_ops: silent after reminder
    collect --> opted_out: STOP
    collect --> closed: abuse
```

| Transition | What triggers it |
|---|---|
| collect → collect | A missing or invalid piece: past date, Sunday, more than 3 days out, invalid or unserviceable pincode. The bot asks again |
| collect → confirm | Every piece is valid. The bot reads back exactly what it will write |
| confirm → writing | An explicit "yes" in any of the 4 languages. The only way to reach a TMS write |
| writing → writing | No response from the TMS. The jobs thread retries with the **same** Idempotency-Key |
| writing → collect | The TMS rejected the write. The bot tells the customer why and asks again |
| writing → done | Confirmed re-attempt, address change, prepaid switch, or RTO ("not ordered", firm refusal) |
| collect → human | The customer asks for a person, or ops takes over. Ops can release back to the bot |
| collect → handed_to_ops | No reply after one reminder. A voice call is placed and the case goes to the ops queue |
| collect → opted_out | STOP in any language. Written to the TMS; no more messages |
| collect → closed | Abuse after one calm warning |

`collect`, `confirm`, `writing` and `done` are the conversation's **stage**; `human`, `handed_to_ops`, `opted_out` and `closed` are its **status**.

## 4. Data model

```mermaid
erDiagram
    SHIPMENTS ||--o{ CONVERSATIONS : "has"
    CONVERSATIONS ||--o{ MESSAGES : "contains"
    CONVERSATIONS ||--o{ EVENTS : "timeline"
    CONVERSATIONS ||--o{ WRITEBACKS : "outbox"

    SHIPMENTS {
        string id PK
        string tenant "hash of TMS key"
        string awb
        string ndr_id "dedupe key"
        string reason_code
        string preferred_language
        json address
        float cod_amount
    }
    CONVERSATIONS {
        string id PK
        string shipment_id FK
        string status "active, human, handed_to_ops, closed, opted_out"
        string stage "collect, confirm, done"
        string language
        json draft "slots collected so far"
        json pending "action awaiting yes"
        string outcome
        int reminders_sent
        float llm_cost_inr
    }
    MESSAGES {
        int id PK
        string conversation_id FK
        string role "customer, agent, ops, system"
        text text
    }
    EVENTS {
        int id PK
        string awb
        string actor "system, agent, customer, ops, tms"
        string type
        json detail "PII masked"
    }
    WRITEBACKS {
        int id PK
        string action "reattempt, address, payment_mode, rto, opt_out"
        string idem_key UK
        string status "pending, confirmed, failed"
        int attempts
    }
    OPT_OUTS {
        string phone_hash PK
    }
```

<details>
<summary>Plain-text version of the overview</summary>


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

</details>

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

## What each table is for
| Table | Purpose |
|---|---|
| `shipments` | NDR snapshot per `(tenant, ndr_id)`. Tenant = hash of the TMS key, so eval keys never mix. Address and payment mode are updated after the TMS confirms a change, so the console matches the TMS |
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
