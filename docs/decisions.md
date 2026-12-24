# Decisions and trade-offs

Each entry gives the decision, why, and what it costs.

## 1. Rules first, LLM optional, and the LLM never writes replies
- **Decision.** Language, intent, dates, slots and addresses come from deterministic rules in `nlu.py`, `dates.py` and `address.py`. Every reply is a reviewed template in four languages. An LLM is called only when the rules recognise nothing, and only to **classify** into a fixed set of intents.
- **Why.**
  - Legal said no customer numbers or addresses in third-party AI logs.
  - Brands said no promises.
  - Ritu wants cost per rescue under ₹10.
  - Rules are instant, free and testable, and score 300/300 on the pilot set. On a blind set of 150 new phrasings they scored 82% on first run (0 unsafe replies, 0 wrong double bookings), and 149/150 after generic fixes; see docs/eval_results.md.
  - A template can't hallucinate a refund or a date.
- **Cost.** Phrasings the rules don't cover fall to the LLM, or to a polite "I didn't get that", then hand-off after 3 tries. Adding a language means writing templates.
- **Free LLM options.** Any OpenAI-compatible endpoint works: Groq (free tier) or Google Gemini (free tier). Prompts are masked either way.

## 2. Confirm, then write
- **Decision.** Nothing goes to the TMS without a read-back and an explicit "yes": "Re-delivery on Tue, 22 Dec, evening (4–8 PM). Shall I book it?" A "no" or a correction goes back to collecting.
- **Why.** This is the main defence against wrong reschedules. It also gives us an audit line: the timeline holds the customer's "yes" next to the exact payload.

## 3. Idempotency: outbox and one key per NDR for re-attempts
- **The problem.** The TMS dedupes only if we send `Idempotency-Key`, and it sometimes loses the response to a write that succeeded.
- **Decision.**
  - The key is `sha256(tenant | awb | ndr_id | "reattempt")` and **ignores the date**. One NDR can only ever get one re-attempt, so even a buggy second request with another date is deduped by the TMS, not double-booked.
  - Address, payment mode, RTO and opt-out set values, so their payload is part of the key.
- **Flow.**
  1. Commit a `pending` outbox row.
  2. POST. The client retries 5xx and timeouts **with the same key**.
  3. Still no answer? GET the shipment. If the change is there (for a re-attempt: matching `next_attempt` *and* a `REATTEMPT_SCHEDULED` event newer than our row), mark it `confirmed` (`lost_response_verified` in the timeline).
  4. Otherwise it stays `pending`, the customer hears "we're confirming", and the worker retries later with the same key.

```mermaid
flowchart TD
    Y(["Customer says yes"]) --> K["key = sha256(tenant · awb · ndr_id · action)"]
    K --> E{"Outbox row with<br/>this key exists?"}
    E -- "yes, confirmed" --> DUP["Return confirmed<br/>no TMS call (deduped)"]
    E -- "no" --> X{"Conflicting write<br/>already confirmed?<br/>e.g. RTO vs re-attempt"}
    E -- "yes, pending" --> RB
    X -- "yes" --> BLK["Blocked · conflict<br/>sent to ops"]
    X -- "no" --> INS["INSERT pending row<br/>commit before the network call"]
    INS --> POST["POST with Idempotency-Key<br/>client retries 5xx / 429 with the same key"]
    POST -- "200, matches payload" --> OK["confirmed · tms_ack"]
    POST -- "200, different next_attempt" --> CF["conflict · sent to ops"]
    POST -- "4xx business error<br/>BAD_DATE, NOT_SERVICEABLE" --> F["failed · reason told<br/>to the customer"]
    POST -- "no response / still 5xx" --> RB{"GET /v1/shipments/{awb}<br/>change already there?"}
    RB -- "yes" --> V["confirmed · lost_response_verified"]
    RB -- "no" --> P["stays pending<br/>worker retries later, same key"]
    P -.-> RB
```
- **Guards.**
  - A confirmed row is never re-sent.
  - Re-attempt and RTO are mutually exclusive. The sandbox would accept both; we don't.
  - If a 200 comes back with a different `next_attempt` (the key was reused for another date), it is marked `conflict` and sent to ops.
- **Proof.**
  - `tests/test_writeback.py` runs 60 NDRs × 3 attempts at 40% 500s and 40% lost responses: never more than one re-attempt.
  - The chaos eval runs 300 conversations with 0 double reschedules.

## 4. Rate limiting: token bucket per API key
- **Decision.**
  - 25 requests/min sustained with a burst of 5, so we can never exceed 30 in any 60 s window. The sandbox uses a fixed window and returns `Retry-After: 51`, which would stall a live chat for nearly a minute. A live request therefore has a 20 s budget (`LIVE_BUDGET_S`): past it, the write stays in the outbox, the customer is told it is in progress, and the background job finishes it.
  - One bucket **per key**, because the eval passes its own `tms_api_key` per conversation. Nothing is shared or cached across keys except pincode serviceability (global reference data).
  - The poller is low priority: it only takes a token when at least 3 are free, so live chats always have headroom.
  - On a 429 we empty the bucket and pause every caller on that key until `Retry-After`.

```mermaid
flowchart TD
    REQ(["TMS request for API key K"]) --> BK["Bucket for K<br/>25 tokens/min · burst 5"]
    BK --> PR{"Caller"}
    PR -- "live chat / eval hook<br/>needs 1 token" --> T{"Token available<br/>and K not paused?"}
    PR -- "poller<br/>needs 3 tokens, so 2 stay free" --> T
    T -- "yes" --> SEND["Take 1 token · send"]
    T -- "no" --> W{"Wait fits in the<br/>20 s live budget?"}
    W -- "yes" --> T
    W -- "no" --> OB["Give up for now<br/>write stays in the outbox<br/>customer told it is in progress"]
    SEND --> RES{"Response"}
    RES -- "2xx" --> DONE(["Done"])
    RES -- "429" --> PEN["Empty bucket · pause every caller<br/>on K until Retry-After"] --> W
    RES -- "5xx / timeout" --> BO["Backoff with jitter<br/>same Idempotency-Key"] --> W
    RES -- "4xx business error" --> NR(["Not retried"])
```

## 5. Polling plus webhook
Karan said the webhook drops events, so the poller is the source of truth. It reads every page and dedupes on `(tenant, ndr_id)`. The webhook is only a hint for speed: on receipt we re-read that AWB from the feed.

```mermaid
flowchart LR
    POLL["Poller · every 2 min<br/>GET /v1/ndr, all pages<br/>low priority tokens"] --> DD{"(tenant, ndr_id)<br/>seen before?"}
    WH["Webhook ndr.created<br/>(may drop events)"] -. "hint: re-read this AWB" .-> DD
    DD -- "yes" --> SKIP(["Ignore"])
    DD -- "no" --> AGE{"NDR less than<br/>2 h old?"}
    AGE -- "yes" --> MSG(["Open conversation<br/>send first message"])
    AGE -- "no" --> BL(["Backlog for the desk<br/>no automatic message"])
```

Only NDRs from the last 2 h (`AUTO_CONTACT_MAX_AGE_H`; the brief's goal is contact within 30 min) are contacted automatically. Older ones show as "backlog" for the desk, because messaging someone about a week-old failed delivery is spam.

## 6. STOP scope (open question for Legal)
- **Decision.** STOP immediately closes the chat, calls the TMS opt-out, replies once, and the bot never replies again. Ops sending is blocked too.
- **Scope.** Default **per shipment** (`OPT_OUT_SCOPE=shipment`): that's how the TMS models it (`/shipments/{awb}/opt-out`), and the sandbox reuses the same fake phone numbers for every NDR, so a per-phone block would silence unrelated test customers.
- **Production.** `OPT_OUT_SCOPE=phone` blocks the person across future shipments (hashed phone, never stored in clear in the opt-out table).
- **Strictness.** STOP detection is deliberately strict: "stop wasting my time" is abuse, not an opt-out (the gold labels agree). Opt-outs also cover "unsubscribe", "मैसेज बंद करो", "நிறுத்துங்கள்" and "stop bhejna band karo".

## 7. PII policy
- **Sent to an LLM (only when the rules fail):** text with phones, emails, all 4+ digit runs, house numbers and the customer's name masked. Addresses are **never** sent: address parsing is local.
- **Timeline and logs:** customer text is stored masked. A logging filter masks every log record, including uvicorn access logs.
- **Ops console:** behind a login. The phone is shown as `XXXXXX1234`. Name and address are shown, because the desk needs them to deliver.
- **Tests:** canary phone and email never appear in the LLM request body, the timeline or the logs.

## 8. Address handling
The courier needs a house number, landmark and pincode (Fatima). An address counts only if it contains a number. A pincode is checked for format (6 digits, not starting with 0), then with the TMS pincode endpoint, before we ask for confirmation. The invalid pincode is quoted back ("41102 doesn't look right"). After three bad pincodes the chat goes to the desk.

## 9. Things deliberately not done
- **No re-attempt booked automatically after an address change or prepaid switch.** That would be a date the customer never chose. Open question 1 for the client.
- **No second reminder.** Ritu: "One reminder. Then it comes to my team. We don't spam."
- **Single process.** Per-conversation locks are in-memory, so we run one uvicorn worker. Scaling out would move the lock into Postgres (`SELECT … FOR UPDATE` on the conversation row).

## 10. Walkthrough role-play: explaining a wrong reschedule to Ritu
1. **Own it, with the timeline.** "Shipment X was booked for Tuesday evening. The timeline shows what the bot read back, the customer's 'yes', and the TMS response with the key it used."
2. **Classify the cause:**
   - Misunderstood date, e.g. "kal" read as tomorrow when they meant something else. The read-back used a full date and weekday, so this is rare, but we add the phrase to the test suite.
   - The customer changed their mind after confirming. They can tell the bot, which routes changes to the desk.
   - A system double-write. Impossible by design: one key per NDR. Show the outbox row.
3. **Fix now:** the desk re-books in the TMS, and the conversation records the correction.
4. **Prevent:** add the case to the regression suite, and track "post-confirmation change requests" as a guardrail metric.

## 11. What I would measure in week 1

```mermaid
flowchart LR
    S["Days 1–2 · Shadow<br/>bot proposes, desk approves<br/>measure agreement + wrong writes"] --> G1{"Wrong writes < 1%?"}
    G1 -- "no" --> FIX["Fix rules / prompts<br/>stay in shadow"] --> S
    G1 -- "yes" --> AB["Days 3–7 · Two pilot brands<br/>NDRs randomised 50/50"]
    AB --> T["Treatment<br/>bot contacts the customer"]
    AB --> CTL["Control<br/>handled as today"]
    T & CTL --> CMP{"Treatment RTO clearly<br/>below control,<br/>guardrails green?"}
    CMP -- "yes" --> EXP(["Expand to more brands"])
    CMP -- "no" --> FIX
```

See the end of `discovery.md`:
- shadow mode, then a 50/50 randomised control
- contact within 30 min, reply rate, outcome mix by reason and language
- re-attempt **delivered** rate
- wrong-write audit, opt-out, takeover and abuse rates
- TMS retries and 5xx, and cost per rescue

## 12. Production channel: WhatsApp (designed, not built)
- **Why web chat for the pilot.** The brief leaves the channel to us. WhatsApp's free test number can only message 5 phone numbers verified by hand, so judges could not use it on the live link, and a real sender needs Meta business verification and approved templates. The web chat runs the same agent and is testable by anyone.
- **What changes for WhatsApp: one adapter, nothing else.** Every channel already calls `handle_message(conversation, text)`, so the rules, the confirm-before-write step and the outbox stay as they are.

```mermaid
sequenceDiagram
    autonumber
    participant I as ingest.py
    participant WA as WhatsApp Cloud API
    actor C as Customer
    participant H as /webhooks/whatsapp (new)
    participant A as agent.handle_message

    I->>WA: template "ndr_rescue" (name, brand, reason) + quick-reply buttons
    WA->>C: message on WhatsApp
    C->>WA: "kal shaam ko"
    WA->>H: webhook (message id, wa_id, text)
    H->>H: verify X-Hub-Signature-256 · dedupe on message id · 200 OK at once
    H->>A: handle_message(conversation for wa_id, text)
    A-->>H: replies (read-back, "Done!")
    H->>WA: POST /{phone_number_id}/messages (free-form, inside the 24 h window)
    WA->>C: reply
```

- **Things the adapter must handle:**
  - **First message is a template.** Outside the 24 h customer-service window WhatsApp only allows a pre-approved template (category *utility*), one per language. After the customer replies, free-form replies are allowed for 24 h, which covers the whole conversation.
  - **The one reminder** must also be a template if the 24 h window has closed.
  - **Webhook retries.** Meta re-delivers when we are slow, so reply 200 immediately, process in the background and dedupe on the WhatsApp message id (the same idea as `ndr_id` for the TMS feed).
  - **Security.** Verify `X-Hub-Signature-256` with the app secret; the access token lives in a secret, never in the repo.
  - **Identity.** Map `wa_id` (the phone) to the open conversation for that shipment. Store only the hashed phone, like `opt_outs`.
  - **Opt-out and consent.** STOP keeps working through the same pre-check. The brand must collect WhatsApp opt-in at checkout (DPDP consent); without it we fall back to SMS with a link to the web chat.
  - **Receipts.** Delivered and read statuses become timeline events, which also gives a real "reply rate" metric.
  - **Voice notes and images** are out of scope for v1: the bot asks the customer to type, or hands off to ops.
- **Cost.** Meta charges per template message, and a utility template in India costs a fraction of a rupee (check the current rate card at launch). Replies inside the 24 h window are free. Even with one template and one reminder per NDR this stays far below Ritu's ₹10 per rescue.
- **Effort.** About a day: the webhook route, a sender, template submission, and tests with recorded webhook payloads.

## 13. Key numbers at a glance
| What | Number | Where it comes from |
|---|---|---|
| TMS rate limit we run at | 25 requests/min per key, burst 5 (TMS allows 30) | `tms.py` token bucket; poller needs 3 free tokens so live chats keep 2 |
| Live reply budget | 20 s (`LIVE_BUDGET_S`), then the write finishes from the outbox | the sandbox's `Retry-After: 51` would otherwise freeze a chat |
| Live latency under load | p50 6.6 s · p95 11.6 s · max 19.8 s (28 parallel conversations) | `scripts/live_load.py` on the Render deployment |
| Full NDR feed | 2,000 NDRs, 41 requests, 92 s, 0 × 429 | real poller against the sandbox |
| Pilot eval | 300/300, clean and with 30% 500s + 20% lost responses | `scripts/eval_harness.py [--chaos]` |
| Unseen phrasings, first run | 82% (blind) and 74% (harder blind, Tamil 42%) | written by separate LLM sessions; the honest estimate |
| Unsafe promises · double reschedules | 0 · 0 across every eval | output filter + one re-attempt key per NDR |
| AI cost per rescue | ₹0 (rules only); under ₹0.01 per LLM fallback call if enabled | Ritu's ceiling is ₹10; an RTO costs the brand ₹150–200 |
| Reminder and hand-off | one reminder after 30 min, hand to ops 60 min later | `REMINDER_AFTER_MIN`, `HANDOFF_AFTER_REMINDER_MIN` |
| Auto-contact window | NDRs younger than 2 h; older ones go to the desk's backlog | `AUTO_CONTACT_MAX_AGE_H` |
| Tests | 196 automated, plus live smoke (8/8), load, restart, browser (17/17) and voice checks | README "Testing" |

## 14. Known limitations (and what I would do next)
| Limitation | Why it is acceptable for the pilot | Next step |
|---|---|---|
| Rules-based understanding misses unseen phrasing (74–82% on first runs) | Misses mostly make the bot ask again; confirm-before-write stops wrong writes, and the ops queue catches the rest | Turn on the masked LLM fallback for unrecognised messages, and add each miss from the transcript audit as a test |
| Web chat, not WhatsApp | Anyone can test it on the live link; WhatsApp's free test number reaches only 5 verified phones | WhatsApp adapter (section 12), about a day |
| Voice call is simulated in the browser | Free and testable live; same agent behind it | Exotel or Twilio for the audio, same `handle_message` |
| One process; locks are in memory | The pilot's volume fits one worker | Move the lock to Postgres (`SELECT … FOR UPDATE`) and run several workers |
| STOP is per shipment by default | The TMS models opt-out per shipment, and the sandbox reuses phone numbers | Switch `OPT_OUT_SCOPE=phone` once Legal confirms (open question 3 in the discovery note) |
| No automatic re-attempt after an address change or prepaid switch | It would book a date the customer never chose | Ask the customer for a slot in the same chat, once the client agrees (open question 1 in the discovery note) |
| Sandbox NDRs never reply, so live "rescued %" looks low | Only seeded demos and eval conversations reply | Real traffic in shadow mode gives the true reply and rescue rates |
