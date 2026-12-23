# `idempotency_keys`

The TMS sandbox sometimes loses the response to a write that actually succeeded
server-side (stated in the brief, confirmed in practice: timeouts and 5xx on write
calls that still land). Naive retry-on-failure would double-reschedule, double-update
an address, or flip `switch_prepaid` twice.

`idempotency_keys` is the durable record that prevents that. Every mutating call to
the TMS (`TMSClient.write_back`) is identified by a deterministic key built from
`(operation_type, shipment_awb, hash(payload))` — the same logical write always
produces the same key, whether it's the agent's first attempt or a retry after an
ambiguous failure.

Before calling the TMS, `write_back` checks this table for that key:

- **Found, `status='succeeded'`** — return the stored `result` without calling the
  TMS again. The write already happened; this is a safe no-op.
- **Not found** — proceed. Call the TMS, and only on an ambiguous failure
  (timeout/5xx) perform a reconciliation read (`get_ndr` / the relevant read
  endpoint) to check whether the mutation landed anyway before deciding whether to
  retry. Record the outcome here regardless of which path led to it.

This is the "Idempotency Barrier" pattern: a durable, keyed record written in the
same transaction as the business mutation it guards, so a concurrent or retried
request either finds the prior result or safely proceeds — never both. Postgres
(not Redis) is used because the TMS's own flakiness means "did this already
happen?" may need answering hours later, and durability-by-default matters more
here than raw throughput this project will never need.
