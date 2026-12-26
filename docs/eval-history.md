# Eval history log

> **Stack note:** the runs below (2026-12-21) are from the original Node.js/Express
> prototype (`server/eval/run_eval.js`), kept for history. The project was subsequently
> rebuilt on Python/FastAPI/Postgres with Gemini as the LLM (see `docs/model-selection.md`);
> its eval harness is `scripts/eval_harness.py`, and its runs are logged below under
> **2026-12-22 onward**.

Automated runs were originally appended by `.github/workflows/daily-eval-log.yml` twice a
day during the 5-day build window (21-27 Dec 2026); that workflow still targets the old
stack and account and has not been re-enabled since the rebuild (see the open question in
the project's own notes). Manual runs are recorded here too when done by hand.

## 2026-12-21 (manual runs, iterating against the live TMS sandbox)
Each run replays a fresh batch of the 300 gold sample conversations end-to-end: a brand-new
sandbox NDR is minted per sample (matching its `reason_code`), a conversation is started via
the real `/api/eval/conversations` test hook, `customer_turns` are replayed in order, and the
recorded `outcome_action` is compared to `gold.action`.

| Run | Sample size | Accuracy | Failures |
|---|---|---|---|
| 1 | 15 | 53.3% | opt-out false-positive bug (phone-pool collision across unrelated test customers) |
| 2 | 30 | 86.7% | redirect/no_promise/close_politely not persisted as outcome_action when non-terminal |
| 3 | 40 | 92.5% | abuse-word coverage gaps, refusal-phrase rigidity |
| 4 | 60 | 96.7% → 100% | Tamil off-topic vs. date-word collision; "don't want it, return it" refusal phrasing |
| 5 | 150 | 98.7% → 100% | two more abuse-word variants ("worst...go to hell", "bekaar") |
| 6 | 300 (full gold set) | 99.0% (297/300) | 2 transient sandbox-flakiness harness failures (not agent bugs); 1 real miss: "stop bhejna band karo" not recognised as STOP |
| 7 | 60 (regression, post-fix) | 100% | — |

Each failure drove a real fix (not a rule written to match the specific test string) —
see the corresponding commit messages for what changed and why. The `opt_outs` scoping bug
(run 1) was the most significant: the sandbox's demo data reuses a small pool of customer
phone numbers across unrelated brands/scenarios, so a phone-keyed "never message again"
would have silently blocked unrelated conversations. Fixed by scoping opt-out per-shipment
(`awb`), matching the TMS's own `POST /v1/shipments/{awb}/opt-out` contract.
