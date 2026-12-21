# Discovery note: NDR rescue pilot (Dellivery)

## Users and today's process
| User | Need |
|---|---|
| **Customer** whose COD delivery failed | Fix it in one short chat, in their language (Hinglish in the north, Hindi script in UP/Bihar, Tamil in TN) |
| **NDR desk** (40 people, Gurugram; lead: Fatima) | See every case, take over any chat, stop wasting calls on unreachable customers |
| **Ops head** (Ritu) | Rescued count, RTO rate, cost per rescue she can defend to finance |
| **TMS team** (Karan) | No double re-attempts (couriers get penalised), no hammering of a legacy API |

**Today:** the desk calls from a spreadsheet and reaches about 35% of customers, often after the courier has already marked RTO. Each RTO costs the brand ₹150–200, and brands are leaving over RTO rates.

**Where it breaks:** calls are slow and late, with no written outcome or audit trail. Someone once offered a 10% discount and the brand billed Dellivery. A vendor once retried a reschedule, and the courier got the same parcel twice.

## Success metrics
| Metric | Baseline | Pilot target (4 weeks) | Source |
|---|---|---|---|
| RTO rate, pilot brands | 31% | **< 24%** | TMS final status |
| Re-attempt success (delivered on the re-attempt we booked) | n/a | **> 70%** | TMS delivery events |
| Median time to resolve (NDR to outcome written) | hours to days | **< 2 h** | our timeline |
| Contacted within 30 min of the NDR | ~0% (35% ever reached) | > 95% | our timeline |
| Rescue rate (re-attempt, address fix or prepaid ÷ contacted) | n/a | tracked, by reason and language | console |
| Cost per rescued shipment | n/a | **< ₹10** (Ritu's threshold) | LLM tokens × price ÷ rescues |
| **Guardrails:** wrong writes (audited sample), double re-attempts, opt-out rate, takeover rate, promise violations | n/a | 0 double re-attempts, 0 promises, wrong writes < 1% | audit + outbox |

"Rescued" in our console means an outcome was **written**. The real proof is delivery on the re-attempt, so week 1 also pulls final TMS statuses.

## Scope (pilot)
- **NDR reasons:** all five in the feed: not reachable, future delivery, address issue, COD not ready, refused / not ordered.
- **Outcomes written to the TMS:** re-attempt (today to +3 days, no Sundays, three slots), address + landmark + pincode (checked for serviceability first), switch to prepaid (the TMS sends the link), RTO when the customer insists, opt-out.
- **One channel:** a WhatsApp-style web chat. The same `handle_message()` can sit behind the WhatsApp Business API later.
- **Four languages:** English, Hinglish, Hindi (Devanagari) and Tamil (Tamil script). The bot replies in the script the customer writes in.
- **Ops console:** live list with filters, transcript and timeline, takeover and release, and metrics.

## Non-scope (and why)
- **Refunds, discounts, free delivery:** forbidden by the brands. The bot declines politely and offers re-attempt, prepaid or return.
- **Voice calls, courier reassignment, changing the order:** not needed to prove the rescue rate.
- **Arguing with "not ordered":** verify once ("maybe a family member ordered it?"), then RTO if they insist, as Ritu asked.
- **Free-form LLM replies:** every customer-facing sentence is a reviewed template. The LLM (optional) only classifies unclear messages.

## Risks and mitigations
| Risk | Mitigation |
|---|---|
| Double re-attempt from retries or lost responses | Outbox, one idempotency key per NDR, read-back before any retry, a single write per confirmed action |
| TMS slow, flaky, 30 req/min | Token bucket per key at 25/min, backoff with jitter, `Retry-After`, polling as low priority, webhook only as a hint |
| Wrong reschedule or address | Explicit read-back ("Tue, 22 Dec, evening 4–8 PM. Shall I book it?"), so nothing is written without "yes". Pincode validated by the TMS before the write |
| PII in third-party AI logs (Legal, DPDP Act) | Rules-first NLU, so most messages never reach an LLM. When one does, phone, email, digits, house numbers and name are masked. Addresses are parsed locally, never by the LLM. Logs are masked too |
| Promises of money | Templates contain none. An output filter in four languages blocks the message and escalates if one ever slips through |
| Spam, angry customers | One reminder only, quiet hours for reminders, abuse closes politely, STOP is honoured immediately and written to the TMS |
| Language quality | Native-script templates, script mirroring, and an eval on 300 real-style chats per language |

## Hidden constraints found in the kick-off call
Each of these is now in code or config:
- Webhook "drops events", so poll the paginated feed anyway (50 per page).
- Idempotency-Key dedupes "only if you send it".
- Check the pincode endpoint before writing an address.
- One reminder, then hand to the desk.
- STOP calls the opt-out endpoint and the customer is never messaged again.
- If cost per rescue is above ₹10, Ritu "needs a story for finance".

## Open questions for the client
1. Does an address update trigger a re-attempt automatically, or should we also book a slot? (We only update the address today.) The same question applies after the switch to prepaid.
2. Is there a cap on attempts per shipment? Some NDRs are already on attempt 2.
3. **STOP scope:** the TMS opt-out is per AWB, but Legal's intent sounds per person. Can we block by phone number across shipments? This is configurable, and the default is per shipment.
4. How long after an NDR does the courier mark RTO? That is our real rescue window.
5. Quiet hours for outbound messages? We assumed 21:00–09:00 IST for reminders.
6. Who owns cases handed to the desk, and what is their SLA?

## Rollout and week-1 measurement
1. **Days 1–2, shadow:** the bot proposes outcomes and the desk approves them in the console. Measure agreement and wrong-write rate.
2. **Days 3–7, live on two pilot brands, 50% of NDRs, randomised.** The other 50% is a **control group** handled as today. Compare RTO rate between the arms to prove the rescues are incremental. Daily: contact within 30 min, reply rate, outcome mix by reason and language, re-attempt success, takeover rate, opt-outs, TMS retries and 5xx, and cost per rescue. Fatima's team audits 50 transcripts a day.
3. **Expand** when wrong writes are under 1% and RTO in the treatment arm is clearly below control. Then add more brands, and the WhatsApp Business API.
