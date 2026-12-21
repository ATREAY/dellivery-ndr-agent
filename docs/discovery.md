# Discovery note: NDR rescue pilot (Dellivery)

## Users and today's process
| User | Need |
|---|---|
| **Customer** whose COD delivery failed | Fix it in one short chat, in their language (Hinglish in the north, Hindi script in UP/Bihar, Tamil in TN) |
| **NDR desk** (40 people, Gurugram; lead: Fatima) | See every case, take over any chat, stop wasting calls on unreachable customers |
| **Ops head** (Ritu) | Rescued count, RTO rate, cost per rescue she can defend to finance |
| **TMS team** (Karan) | No double re-attempts (couriers get penalised), no hammering of a legacy API |

**Today:** the desk calls from a spreadsheet and reaches about 35% of customers, often after the courier has already marked RTO. Each RTO costs the brand ₹150–200, and brands are leaving over RTO rates. **Where it breaks:** calls are slow and late, with no written outcome or audit trail. Someone once offered a 10% discount and the brand billed Dellivery; a vendor once retried a reschedule and the courier got the same parcel twice.

## Success metrics
| Metric | Baseline | Pilot target (4 weeks) |
|---|---|---|
| RTO rate, pilot brands (TMS final status) | 31% | **< 24%** |
| Re-attempt success (delivered on the re-attempt we booked) | n/a | **> 70%** |
| Median time from NDR to outcome written | hours to days | **< 2 h** |
| Contacted within 30 min of the NDR | ~0% (35% ever reached) | > 95% |
| Rescue rate (outcome written ÷ contacted; proof = delivered on re-attempt) | n/a | tracked by reason and language |
| Cost per rescued shipment (LLM tokens × price ÷ rescues) | n/a | **< ₹10** (Ritu's threshold) |
| **Guardrails:** double re-attempts, promises of money, wrong writes (audited sample), opt-out and takeover rates | n/a | 0, 0, < 1%, watched daily |

## Scope (pilot)
- **All five NDR reasons** in the feed: not reachable, future delivery, address issue, COD not ready, refused / not ordered.
- **Outcomes written to the TMS:** re-attempt (today to +3 days, no Sundays, three slots), address + landmark + pincode (serviceability checked first), switch to prepaid (the TMS sends the link), RTO when the customer insists, opt-out.
- **One channel:** a WhatsApp-style web chat; the same `handle_message()` can sit behind the WhatsApp Business API later.
- **Four languages:** English, Hinglish, Hindi (Devanagari), Tamil (Tamil script); replies mirror the customer's script.
- **Ops console:** filters, transcript and timeline, takeover and release, metrics.

## Non-scope (and why)
- **Refunds, discounts, free delivery:** forbidden by the brands; the bot declines and offers re-attempt, prepaid or return.
- **Voice calls, courier reassignment, changing the order:** not needed to prove the rescue rate.
- **Arguing with "not ordered":** verify once ("maybe a family member ordered it?"), then RTO if they insist, as Ritu asked.
- **Free-form LLM replies:** every customer-facing sentence is a reviewed template; the optional LLM only classifies unclear messages.

## Risks and mitigations
| Risk | Mitigation |
|---|---|
| Double re-attempt (retries, lost responses; Idempotency-Key dedupes "only if you send it") | Outbox, one key per NDR, read-back before any retry |
| TMS slow, flaky, 30 req/min; webhook "drops events" | Token bucket per key at 25/min, backoff with jitter, `Retry-After`; poll the paginated feed, webhook only a hint |
| Wrong reschedule or address | Read-back ("Tue, 22 Dec, evening 4–8 PM. Shall I book it?"), nothing written without "yes"; pincode checked with the TMS first |
| PII in third-party AI logs (Legal, DPDP Act) | Rules-first NLU; if an LLM is used it sees masked text only, never addresses; logs masked |
| Promises of money | No template contains one; a 4-language output filter blocks and escalates |
| Spam, angry customers | One reminder then hand to the desk, quiet hours, abuse closes politely, STOP honoured at once and written to the TMS |
| Language quality | Native-script templates, script mirroring, evals on the 300 pilot chats plus blind sets of new phrasings |

## Open questions for the client
1. Does an address update or a switch to prepaid trigger a re-attempt automatically, or should we also book a slot?
2. Is there a cap on attempts per shipment? Some NDRs are already on attempt 2.
3. **STOP scope:** the TMS opt-out is per AWB, but Legal's intent sounds per person. Block by phone across shipments? (Configurable; default per shipment.)
4. How long after an NDR does the courier mark RTO? That is our real rescue window.
5. Quiet hours for outbound messages? We assumed 21:00–09:00 IST for reminders.
6. Who owns cases handed to the desk, and what is their SLA?

## Rollout and week-1 measurement
1. **Days 1–2, shadow:** the bot proposes outcomes and the desk approves them in the console. Measure agreement and wrong-write rate.
2. **Days 3–7, live on two pilot brands, 50% of NDRs, randomised;** the other 50% is a **control group** handled as today. Compare RTO rates between arms to prove the rescues are incremental. Daily: contact within 30 min, reply rate, outcome mix, re-attempt success, takeovers, opt-outs, TMS retries and 5xx, cost per rescue. Fatima's team audits 50 transcripts a day.
3. **Expand** when wrong writes are < 1% and treatment RTO is clearly below control.
