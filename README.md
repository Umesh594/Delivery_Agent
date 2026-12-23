# Dellivery NDR Rescue

Backend scaffolding for an agent that will contact customers after a failed
COD delivery attempt and write the resolved outcome back to Dellivery's TMS.

## What's here so far

- Postgres schema (via Alembic): shipments, conversations, messages, timeline
  events, idempotency keys.
- A TMS sandbox client (`app/tms/client.py`) with rate limiting, retry/backoff
  on transient failures, and idempotent write-back (a deterministic
  operation+payload hash is checked before every mutating call, so a retried
  write never double-applies).

## Running it

```
cp .env.example .env   # adjust DATABASE_URL if not using the default port
alembic upgrade head
```

## Trying the TMS client against the real sandbox

```
python scripts/tms_stress_test.py --writes 40
```

Paginates through the sandbox's NDR feed and does real write-backs + idempotent
replay checks against it.

More to come (the actual conversational agent, safety layer, and ops console).
