# Dellivery NDR rescue agent

An agent that contacts customers after a failed cash-on-delivery attempt, in their language and script, and fixes what can be fixed. It can book a new slot, correct the address (pincode checked with the TMS first), or switch the order to prepaid. When the customer insists, it confirms the return. Every outcome is written back to the TMS idempotently, and the NDR desk can watch and take over any conversation.

**Live:** https://dellivery-ndr-agent.onrender.com · **Ops console:** `/console` (user `ops`, password `dellivery-demo`) · **Health:** `/health`

## Results

| | Clean TMS | Chaos TMS (30% 500s + 20% lost write responses) |
|---|---|---|
| Outcome accuracy on the 300 sample conversations | **300/300 (100%)** | **300/300 (100%)** |
| Replies in the customer's script (Tamil, Devanagari or Roman) | 300/300 | 300/300 |
| Double reschedules | 0 | 0 |
| Refund or discount promises | 0 | 0 |
| AI cost per rescued shipment | **₹0.00** (rules handled every message; LLM fallback never needed) | ₹0.00 |

**New phrasings:** the pilot score is optimistic, because the rules were written against those 300. On a **blind set of 150 new conversations** written by a separate LLM session that never saw the code, the first run scored **123/150 (82%)**, with 0 unsafe promises and 0 double reschedules. Most misses were the bot asking again, not a wrong write. After fixing the generic gaps it exposed (with a test for each), the set scores 149/150. A second, deliberately harder blind set (terse, typos, Tanglish, self-corrections) scored **111/150 (74%)** on first run, with Tamil the weak spot; it scores 148/150 after fixes. Expect real unseen traffic between those first-run numbers: the confirm-before-write step and the ops queue catch the rest. The full story is in [docs/eval_results.md](docs/eval_results.md#how-well-it-generalises-read-this-first).

Full per-action and per-language tables are in [docs/eval_results.md](docs/eval_results.md). Ritu's threshold was ₹10 per rescue. If the optional LLM fallback is on, each call costs under ₹0.01 at Gemini Flash list price (about 400 tokens in, 60 out), and it is only used for messages the rules don't recognise.

Live check against the **real** sandbox: `python scripts/live_smoke.py --app https://dellivery-ndr-agent.onrender.com` creates a fresh tenant and NDRs, talks through the eval hooks, then reads the TMS back (8/8 passing). The real poller paginated all 2,000 NDRs with 41 requests in 92 s, with no 429s; the one 500 was retried.

## Screenshots

**Ops console:** live metrics, TMS health, filters, and a Tamil address conversation with its timeline and the confirmed outbox write. The shipment panel shows the corrected address once the TMS has confirmed it.

![Ops console](docs/img/console.png)

| Tamil address fix | Hinglish self-correction | Discount request refused | Voice call (bonus) |
|---|---|---|---|
| ![Tamil chat](docs/img/chat_tamil.png) | ![Hinglish chat](docs/img/chat_hinglish.png) | ![Refusal chat](docs/img/chat_refusal.png) | ![Voice call](docs/img/voice_call.png) |
| Address, landmark and pincode (checked with the TMS) read back in Tamil script, written after "ஆமா" | "kal subah… nahi nahi, budhvaar ko shaam" books **Wednesday evening**, not tomorrow morning | No price change promised; the bot offers only what it can do | The bot speaks, then listens until the customer pauses |

## Requirements map

| Requirement | Where |
|---|---|
| **M1** Discovery note | [docs/discovery.md](docs/discovery.md) |
| **M2** TMS client: retries and backoff, rate limit, pagination, idempotent writes | [app/tms.py](app/tms.py), [app/writeback.py](app/writeback.py), [tests/test_tms_client.py](tests/test_tms_client.py), [tests/test_writeback.py](tests/test_writeback.py) |
| **M3** Conversation agent: right flow per reason, customer's language, structured outcome, confirm-back, one reminder, polite close | [app/agent.py](app/agent.py), [app/nlu.py](app/nlu.py), [app/address.py](app/address.py), [app/dates.py](app/dates.py), [app/templates.py](app/templates.py), [tests/test_agent.py](tests/test_agent.py) |
| **M4** Write-back and per-shipment timeline | [app/writeback.py](app/writeback.py), [app/timeline.py](app/timeline.py). Timeline shown in the console |
| **M5** Ops console: live list with filters, conversation view, human takeover, metrics | [app/static/console.html](app/static/console.html), `/api/ops/*` in [app/main.py](app/main.py) |
| **M6** Safety: PII masked in prompts and logs, no promises, STOP opt-out | [app/pii.py](app/pii.py), [app/safety.py](app/safety.py), [tests/test_safety_pii.py](tests/test_safety_pii.py) |
| **G1** Eval harness with outcome accuracy and ₹ per rescue | [scripts/eval_harness.py](scripts/eval_harness.py) |
| **G2** Per-brand config: tone, allowed actions, languages, quiet hours | [config/brands.yaml](config/brands.yaml) |
| **Bonus** Pincode serviceability check | Checked against `GET /v1/pincodes/{pin}` **before** confirming an address |
| **Bonus** Replies in Tamil and Hindi script | Every template exists in Tamil script and Devanagari, and the bot mirrors the script the customer writes in |
| **Bonus** Voice call for customers who don't reply | [app/static/call.html](app/static/call.html), `voice_call_start` in [app/agent.py](app/agent.py), [tests/test_voice.py](tests/test_voice.py). Browser-simulated, see Feature status |

## How it works

```mermaid
flowchart LR
    FEED[["TMS NDR feed<br/>poll every 2 min<br/>webhook as a hint"]] --> AG
    CH(["Web chat · voice call<br/>eval hooks · ops console"]) --> AG
    subgraph AG["agent.handle_message · one lock per conversation"]
        direction LR
        P["Pre-checks<br/>STOP · takeover · abuse"] --> U["Understand<br/>rules in 4 languages<br/>masked LLM fallback"] --> V["Validate<br/>date window · pincode<br/>brand rules"] --> C{"Customer<br/>said yes to the<br/>read-back?"}
    end
    C -- "not yet" --> R["Templated reply<br/>in the customer's script<br/>safety filter"]
    C -- "yes" --> O[("Outbox row<br/>Idempotency-Key")] --> T[["TMS write<br/>read back if the<br/>response is lost"]] --> R
```

1. **Rules first.** Language, intent, dates ("kal", "parso", "நாளை மறுநாள்", "परसों", "next Monday") and addresses are parsed deterministically. The LLM is an optional fallback that only *classifies* masked text into a fixed set of intents. It never writes replies and never sees an address.
2. **Confirm, then write.** Nothing reaches the TMS without a read-back ("Re-delivery on Tue, 22 Dec, evening (4–8 PM). Shall I book it?") and an explicit yes.
3. **Idempotent write-back.**
   - An outbox row is committed before the call.
   - A re-attempt uses one `Idempotency-Key` per NDR, deliberately ignoring the date, so a second re-attempt is impossible.
   - Retries reuse the same key.
   - When the response is lost, we read the shipment back to verify.
   - A write we still can't confirm stays pending and the worker retries it.
4. **Per-key token bucket** at 25/min (the TMS allows 30). Each eval `tms_api_key` gets its own bucket, and the poller only spends tokens when live chats have headroom.

The design reasoning is in [docs/decisions.md](docs/decisions.md) and the architecture in [ARCHITECTURE.md](ARCHITECTURE.md).

## Eval hooks (enabled with `ENABLE_EVAL_HOOKS=true`)

```bash
curl -X POST $APP/api/eval/conversations -H 'content-type: application/json' \
     -d '{"awb":"DLV...","tms_api_key":"tms_..."}'
# -> {"conversation_id":"...","messages":[{"text":"Hi Asha! This is Dellivery about your Plum order ..."}]}

curl -X POST $APP/api/eval/conversations/<id>/messages -H 'content-type: application/json' -d '{"text":"Kal shaam ko bhej do"}'
# -> {"messages":[{"text":"Confirm kar dein: dobara delivery Tuesday, 22 Dec, shaam (4–8 baje). Book kar doon? ..."}]}
```

Both hooks are synchronous. The reply returns only after any TMS write-back has finished. Extra endpoints for debugging:
- `GET /api/eval/conversations/{id}` shows the conversation state.
- `POST /api/eval/conversations/{id}/advance {"minutes": 31}` simulates 31 min of silence and sends the one reminder. Calling it again with `{"minutes": 95}` (measured from now, so past the reminder plus 60 min) hands the conversation to ops.

## Testing

**Final verification, 25 Dec 2026, against the deployed app (commit `19938ca`):** live smoke 8/8 with a brand-new sandbox key, browser click-through 17/17, 196 tests passing, pilot evals 300/300 clean and with chaos, held-out 120/120, blind sets 149/150 and 148/150, and no secrets anywhere in the git history.

| What | How | Result |
|---|---|---|
| Unit and integration tests | `python -m pytest -q` | 196 pass: TMS client, idempotency under chaos, agent flows, red-team, multilingual, fuzz, concurrency, failures, metrics, PII |
| Pilot conversations | `python scripts/eval_harness.py [--chaos]` | 300/300 clean, and 300/300 with 30% 500s plus 20% lost responses |
| Unseen phrasings | `--data data/blind_conversations.jsonl`, `blind2_conversations.jsonl` | First runs 82% and 74% (harder set); 149/150 and 148/150 after fixes |
| Judge-style live check | `python scripts/live_smoke.py --app URL` | 8/8 against the real sandbox, including the deployed app |
| Parallel load on the live app | `python scripts/live_load.py --app URL` | 28 parallel conversations (20 keys plus 8 on one key): all written exactly once. Reply p50 6.6 s, p95 11.6 s, max 19.8 s |
| Kill and restart, TMS outage | `python scripts/restart_check.py` | 7/7: resumes mid-chat; during the outage the customer gets a holding reply under 20 s and the write finishes once after restart; reminder still sent once |
| Browser click-through | `python scripts/browser_check.py URL` (needs `playwright`; set `CHROME_PATH` to use a specific browser binary) | 17/17 in headless Chrome: login, filters, Tamil chat, takeover, release, close, XSS payload shown as text, no duplicate bubbles, scroll kept on refresh, no JS errors |
| Voice call (echo and half-sentences) | `python scripts/voice_check.py URL TOKEN` (needs `playwright`) | Scripted microphone in headless Chrome: the bot's own prompt played back is dropped, a sentence arriving in pieces is sent once after the pause, then "yes" books the slot. Also tried by voice in Chrome |
| PII in logs | canary phone, email, name and key sent through a real server | 0 occurrences in server logs; phone shown as `XXXXXX1234` in the console |
| Fresh clone | clone, `pip install -r requirements-dev.txt`, run the steps above | Works on Python 3.12 and 3.13 |
| Time zones | server in UTC, rules in IST | Sunday and +3-day rules checked at 23:50, 00:10 and 05:00 IST |

## Feature status

| Feature | Status | Notes |
|---|---|---|
| Eval hooks `POST /api/eval/conversations`, `/{id}/messages` | ✅ Live | Synchronous; reply returns after the TMS write-back. Each call may bring its own `tms_api_key` |
| NDR ingestion | ✅ Live | Poller every 2 min (paginated, low priority on the rate limit) + webhook as a hint; dedupe by `ndr_id` |
| Agent flows for all 5 failure reasons | ✅ Live | Re-attempt, address change, prepaid switch, confirmed return, opt-out, polite close |
| English, Hinglish, Hindi (Devanagari), Tamil | ✅ Live | Replies in the script the customer writes in |
| Idempotent write-back + lost-response check | ✅ Live | Outbox + `Idempotency-Key` + read-back; tested with 30% 500s and 20% lost responses |
| Per-shipment timeline | ✅ Live | In the console's conversation view |
| Ops console: filters, transcript, takeover, metrics, TMS health | ✅ Live | `/console`, login below |
| One reminder, then hand to ops | ✅ Live | Background job; `/api/eval/conversations/{id}/advance` fast-forwards time for testing |
| PII masking, no-promise filter, STOP opt-out | ✅ Live | |
| Per-brand config (tone, allowed actions, quiet hours) | ✅ Live | [config/brands.yaml](config/brands.yaml) |
| Bonus: pincode serviceability check | ✅ Live | Checked with the TMS before the address is confirmed |
| Bonus: Tamil and Hindi script replies | ✅ Live | |
| LLM fallback for unrecognised messages | ⚙️ Optional, off in production | Any OpenAI-compatible endpoint (e.g. Gemini Flash free tier) via `LLM_*` env vars; sees masked text only |
| Bonus: voice call for customers who don't reply | ✅ Live (simulated in the browser) | A customer silent after the reminder gets a call, logged as `voice_call_placed`. `/call/{token}` speaks the bot's question in their language and listens (browser speech synthesis and recognition, free; typed fallback). It waits for the customer to finish (sends after a ~2 s pause or a tap on 🎤), keeps the mic off while the bot speaks and drops anything that is just the bot's own voice echoing back. Answers go through the same agent, so the confirm-before-write rule and TMS writes are unchanged. Ops can also start a call from the console (📞). A real phone line would need a paid telephony provider |
| Real WhatsApp channel | ❌ Not built | The web chat at `/chat/{token}` stands in for it; a WhatsApp adapter would call the same `handle_message` |

## Test logins

| What | Where | Login |
|---|---|---|
| Ops console | https://dellivery-ndr-agent.onrender.com/console | user `ops`, password `dellivery-demo` |
| Customer chat | Console → **+ Test NDR** opens a chat link | none (the link carries a random token) |
| TMS sandbox key | Create your own: `curl -X POST https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants -H 'content-type: application/json' -d '{"name":"me"}'` | |

## AI usage log

I used AI coding assistants throughout, as the challenge allows. What they did, and what I did:

| Stage | AI assistant used for | My part |
|---|---|---|
| Reading the pack | Summarising the brief, transcript and TMS docs; listing the buried constraints | Chose scope and non-scope; decided the open questions for the client |
| Sandbox exploration | Writing probe scripts for rate limits, 500s, pagination and idempotency | Read the results; caught that writes without a key double-book and that a re-attempt is accepted after a return |
| Design | Drafting options for idempotency, rate limiting and the state machine | Picked rules-first over an LLM-led agent, confirm-then-write, per-shipment STOP, one process |
| Code | Generating most of the code and tests from my design, then fixing failures | Reviewed every module; I can explain each part (see [docs/decisions.md](docs/decisions.md)) |
| Evaluation | Writing the eval harness; generating a blind held-out set of new phrasings | Used the misses to decide which rules to widen and that the LLM fallback can stay off |
| Deployment | Writing the Dockerfile, Render blueprint and CI | Set up Neon, Render and GitHub; ran the live checks |
| Voice-call bonus | Building the browser call page and its tests | Chose a free, browser-simulated call over paid telephony. Tested it by voice in Chrome: found the bot hearing its own voice through the speakers and half-sentences being sent, and had both fixed |

The product itself uses no paid AI: replies come from templates, and the optional LLM fallback is off in production.

## Run locally

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
export TMS_API_KEY=$(curl -s -X POST https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants \
        -H 'content-type: application/json' -d '{"name":"me"}' | python -c 'import sys,json;print(json.load(sys.stdin)["api_key"])')
uvicorn app.main:app --reload --port 8000   # SQLite by default; open http://localhost:8000/console (pick another port if 8000 is busy)
```

In the console, **+ Test NDR** creates a fresh NDR in the sandbox and opens the customer's chat in a new tab, so you can play the customer.

```bash
python -m pytest -q                             # 196 tests
python scripts/eval_harness.py [--chaos]         # 300 sample conversations
python scripts/live_smoke.py --app http://localhost:8000   # against the real TMS sandbox
```

## Deploy (free)

**Stack:** Render (free Docker web service) and Neon Postgres (free tier). No card is needed, and the LLM is optional (Groq or Gemini free tiers).

1. Create a Postgres database on [neon.tech](https://neon.tech) and copy its connection string.
2. Push this repo to GitHub. On [render.com](https://render.com), choose **New → Blueprint**, pick the repo, and fill the values [render.yaml](render.yaml) asks for (`DATABASE_URL`, `TMS_API_KEY`, `OPS_PASSWORD`). After the first deploy, set `PUBLIC_URL` to the `onrender.com` URL.
3. Keep it warm: free instances sleep after about 15 idle minutes. Set the GitHub repository variable `APP_URL` so [keepalive.yml](.github/workflows/keepalive.yml) pings `/health`, and add a free UptimeRobot monitor every 5 min as a backup.


## Repository layout

```
app/        agent.py (state machine) · nlu.py · address.py · dates.py · templates.py · safety.py · pii.py
            tms.py (client) · writeback.py (outbox) · ingest.py (poller/webhook/jobs) · main.py (API) · static/ (UI)
config/     brands.yaml
docs/       discovery.md · decisions.md · eval_results.md   (ARCHITECTURE.md is at the root)
scripts/    eval_harness.py · live_smoke.py · live_load.py · restart_check.py · browser_check.py · voice_check.py · latency_probe.py · debug_convs.py
tests/      196 tests: TMS client, idempotency under chaos, adversarial and red-team conversations, multilingual phrasings, fuzz inputs, concurrency, dependency failures, metrics, PII and safety, API
```
