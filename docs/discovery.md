# Discovery note — Dellivery NDR Rescue

## Users
- **NDR desk agents (Fatima's team, ~40 people, Gurugram).** Today they cold-call off a spreadsheet, reach ~35% of customers, and the courier has often already flagged the shipment for return by the time they connect. They need: a live queue, the ability to read what the bot said, and a one-click takeover when a conversation goes sideways (abuse, ambiguity, a write-back failure).
- **Ops head (Ritu).** Wants a dashboard: contacted, resolved, rescued %, cost per rescued shipment, and a clear story if a reschedule goes wrong (no accidental double-booking, no discounts promised).
- **TMS engineer (Karan).** Owns a slow, flaky sandbox (30 req/min/key, random 5xx, pagination). Cares that we don't hammer it and that writes are idempotent — last quarter a double-retried reschedule got a courier double-booked on the same shipment.
- **The customer.** Gets one chat-style message per NDR, in their own language/script, asking exactly what's needed to fix the one problem that caused the failure. They can say STOP and never hear from us again.

## Today's process (as told in the kick-off call)
1. TMS marks an NDR (reason code + courier remark) after a failed attempt.
2. The desk pulls a spreadsheet and calls customers by hand; ~65% are never reached, or reached only after the courier has already queued the RTO.
3. Any fix (new slot, corrected address, COD→prepaid, cancel) is manually re-entered into the TMS.
4. No per-shipment timeline exists beyond the TMS's own shipment history; no agent-level metrics exist.

## What we're building (pilot scope)
An agent orchestrator that: polls the TMS NDR feed (and listens to its webhook as a low-latency nudge, since the webhook is known to drop events), opens one chat conversation per NDR in the customer's detected language, collects a *structured* outcome (new slot / corrected address + pincode check / landmark / COD→prepaid / RTO), confirms it back in-chat, writes it to the TMS idempotently, and gives the desk a live console with full timeline, takeover, and metrics.

## Success metrics (pilot, first 4 weeks per the brief)
| Metric | Baseline | Target |
|---|---|---|
| RTO rate (pilot brands) | 31% | < 24% |
| Re-attempt success rate | — | > 70% |
| Median time to resolve | hours (manual call) | < 2 hours |
| Contact rate within 30 min of NDR | ~35% (manual, often late) | as close to 100% of open NDRs as the poll/webhook latency allows |
| Cost per rescued shipment | — (manual labour cost) | tracked; flagged if > ₹10 (Ritu's finance threshold) |

**Week-1 real-rollout metrics I'd add beyond the above:** language-detection accuracy vs. self-reported `preferred_language` (the field is frequently `null` or wrong — we detect from the actual reply instead); % of conversations that needed human takeover and *why* (abuse, ambiguous address, write-back failure, pincode unserviceable); idempotency-key collision/replay rate (proves the dedupe is actually firing, not just configured); and p95 TMS write latency, since a slow write delays the courier's next run.

## Scope
**In scope:** the five NDR reason codes in the seed data (`CUSTOMER_NOT_REACHABLE`, `FUTURE_DELIVERY_REQUESTED`, `ADDRESS_ISSUE`, `COD_NOT_READY`, `CUSTOMER_REFUSED`); EN/HI/Hinglish/TA; the TMS sandbox's documented endpoints; a human-takeover console; PII masking in prompts/logs; STOP opt-out.

**Out of scope for the pilot:** outbound voice (bonus, not core); brands outside the seed set; payment reconciliation beyond triggering the TMS's own payment-mode switch; any discount/refund authority (explicitly forbidden by the brand); multi-item partial-return flows; languages beyond the four above (we degrade to a polite English fallback and escalate rather than guess).

## Risks
1. **Double write-backs under TMS flakiness.** Mitigated with a conversation+action-scoped `Idempotency-Key` on every write, and a local idempotency cache so our own retries never even reach the TMS twice for the same outcome.
2. **Rate-limit starvation** when many NDRs land at once (30 req/min/key is low for 2,000 events). Mitigated with a token-bucket limiter per key and backlog-tolerant polling (we don't block the chat on the poll).
3. **Mis-scoped LLM promises.** A model asked to "help" can drift into offering a discount to close a ticket. A deterministic classifier/state-machine handles abuse, off-topic tangents, discount/refund requests, and order-refusal confirmation before the LLM is ever called, so those turns never reach it at all. For the remaining turns the LLM may only resolve the conversation by calling one of four whitelisted structured tools (reschedule, corrected address, landmark, COD→prepaid) — there is no free-text outcome and no refund/discount tool in its schema, so it cannot invent one. Every outgoing message, tool-confirmation or free text alike, is still scanned for forbidden-promise words regardless of source, as a second line of defence.
4. **PII leakage into AI logs/prompts.** Legal was explicit on this call. Phone numbers and pincodes are masked before they reach any log line or LLM prompt; full address text is never sent to an LLM at all.
5. **Address/landmark extraction is heuristic** (regex-based, not a full NER model) — it will misparse unusual phrasing. Mitigated by always showing the parsed result back to the customer for a yes/no confirmation before writing to the TMS, and by routing anything it can't parse to a human rather than guessing.
6. **Sunday / >3-day re-attempt requests.** The TMS only accepts today..+3 days, never Sunday; we clamp and tell the customer which day we actually booked, rather than silently failing the write-back.
