# PRD — Dellivery NDR Rescue Agent

## 1. Problem
~18% of Dellivery's COD shipments fail on first delivery attempt (NDR). A 40-person desk currently calls customers manually, reaching ~35% of them, often after the courier has already queued the shipment for return. Each RTO costs ₹150–200. Brands are churning over high RTO rates.

## 2. Goal
Ship a 5-day pilot: an AI agent that opens a chat-style conversation per NDR, in the customer's own language, resolves the failure (reschedule / address fix / COD→prepaid / confirmed cancellation), writes the outcome back to the TMS, and gives the ops desk a console to monitor and take over.

## 3. Users & jobs-to-be-done
- **Customer:** get a quick, native-language fix without a phone call.
- **NDR desk agent:** monitor a queue, read context instantly, take over a conversation that's gone wrong.
- **Ops head:** see rescue rate, cost, and time-to-resolve; trust that no discount was promised and no re-attempt was double-booked.

## 4. Scope (this document is the single source of truth; see docs/discovery.md for the narrative discovery write-up)
In scope: `CUSTOMER_NOT_REACHABLE`, `FUTURE_DELIVERY_REQUESTED`, `ADDRESS_ISSUE`, `COD_NOT_READY`, `CUSTOMER_REFUSED`; EN / HI / Hinglish / TA; TMS sandbox write-backs; ops console with takeover; PII masking; STOP opt-out (per-shipment, matching the TMS's own `POST /v1/shipments/{awb}/opt-out`).

Out of scope: outbound voice (bonus only), discounts/refunds of any kind, brands outside the seed set, payment reconciliation beyond triggering the TMS's payment-mode switch.

## 5. Architecture
```
TMS sandbox ──(poll + webhook)──▶ orchestrator (Node/Express)
                                      │
                       ┌──────────────┼───────────────┐
                       ▼              ▼               ▼
              deterministic NLU   SQLite (node:sqlite)   TMS write-back client
              + dialogue state       (conversations,      (rate-limited, retried,
              machine (agent/)        messages, timeline)  idempotent)
                       │
                       ▼
          customer chat channel (WhatsApp-style web widget)
                       │
                       ▼
            ops console (live list, filters, takeover, metrics)
```
Key design decision: **the LLM (optional, off unless `ANTHROPIC_API_KEY` is set) never decides the outcome.** A deterministic NLU + state machine decides what happens; an LLM may only rephrase an already-decided, pre-screened sentence. This keeps behaviour reproducible against the gold eval set and makes the "never promise a discount" rule enforceable by a single regex-based safety gate that scans every outgoing message regardless of which code path produced it.

## 6. Functional requirements → implementation
| Requirement | Where |
|---|---|
| M1 Discovery note | `docs/discovery.md` |
| M2 TMS integration (retries, rate limit, pagination, idempotent writes) | `server/src/tms/client.js`, `server/src/util/ratelimiter.js` |
| M3 Conversation agent | `server/src/agent/{nlu,language,dialogue via conversation.js,templates,dates}.js` |
| M4 Write-back + timeline | `server/src/agent/conversation.js` (`executeWriteBack`), `timeline_events` table |
| M5 Ops console | `web/public/*`, `server/src/routes/console.js` |
| M6 Safety | `server/src/util/pii.js`, `server/src/agent/safety.js`, `opt_outs` table |
| G1 Eval harness | `server/eval/run_eval.js` |
| G2 Per-brand config | `server/src/config/brands.js` |
| Test hooks | `server/src/routes/eval.js` (gated by `ENABLE_EVAL_HOOKS=true`) |

## 7. Non-functional requirements
- Never exceed 30 req/min per TMS key (token-bucket limiter).
- Every write carries a conversation+action-scoped `Idempotency-Key`; retries never double-apply.
- No raw phone number, address, or pincode ever reaches an LLM prompt or a log line.
- p95 agent turnaround (NLU → optional write-back → reply) should stay well under TMS's own latency budget; the TMS, not our agent, is the bottleneck.

## 8. Metrics (also surfaced live in the ops console)
Contacted, resolved, rescued %, RTO count, escalated count, opted-out count, median time-to-resolve, ₹ cost per rescued shipment (see `docs/discovery.md` for targets and reasoning).

## 9. Risks
See `docs/discovery.md` §Risks — not duplicated here to avoid drift between the two documents.
