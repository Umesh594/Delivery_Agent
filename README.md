# Dellivery NDR Rescue

An agent that contacts customers after a failed COD delivery attempt (an
NDR event), works out what they actually want in a chat conversation, and
writes the resolved outcome back to Dellivery's TMS. Replies in English,
Hindi, Hinglish, and Tamil.

## What's here so far

**Data layer**
- Postgres schema (via Alembic): shipments, conversations, messages, timeline
  events, idempotency keys, per-brand config.
- A TMS sandbox client (`app/tms/client.py`) with rate limiting, retry/backoff
  on transient failures, and idempotent write-back (a deterministic
  operation+payload hash is checked before every mutating call, so a retried
  write never double-applies).

**Agent**
- A bounded tool-calling loop against Gemini (`app/agent/orchestrator.py`),
  restricted to four whitelisted outcome tools - reschedule, corrected
  address, nearby landmark, switch to prepaid - so there's no path from a
  model response to a discount or refund.
- A deterministic pre-LLM layer that handles STOP opt-outs, abuse, off-topic
  messages, discount requests, and refusal confirmations before the model is
  ever called.
- Date resolution (`app/agent/dates.py`) that grounds relative days ("this
  Saturday", "tomorrow") against the real calendar instead of guessing, and
  rejects a resolved date that's in the past or a Sunday.
- Per-brand tone and allowed-tool configuration (`app/agent/brand.py`,
  `data/brand_configs.json`) - a brand's config can restrict which tools the
  model is even offered.

**Safety**
- Reversible PII redaction (`app/safety/redact.py`) before anything reaches a
  prompt or a log line - phone numbers, pincodes, payment references, and
  address-shaped text are masked, with the real values only substituted back
  at the TMS write-back boundary.
- A no-promise filter (`app/safety/no_promise.py`) that scans every outgoing
  message - templated or model-generated - for discount/refund/free-delivery
  language before it's sent.
- STOP handling (`app/safety/stop.py`) that short-circuits everything else and
  triggers the TMS's own opt-out endpoint.

## Running it

```
cp .env.example .env   # fill in GEMINI_API_KEY, adjust DATABASE_URL if needed
alembic upgrade head
```

## Trying it

```
python scripts/tms_stress_test.py --writes 40     # TMS client against the real sandbox, no LLM
python scripts/eval_harness.py --limit 40         # agent against the gold conversation set, real Gemini calls
```

More to come (the FastAPI app wiring these into a chat/ops API, and the
console).
