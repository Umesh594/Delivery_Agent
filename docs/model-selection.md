# LLM provider and model selection

## Provider: Gemini (Google AI Studio), not Claude

The PRD originally specified the Anthropic Messages API. This project has no
Anthropic API credentials or billing available, so the agent's reasoning
layer (`app/agent/llm.py`) calls the **Gemini API** instead, via direct
`httpx` REST calls to `generateContent` (no vendor SDK, same reasoning as the
rest of this codebase's "call the public API directly" pattern used for the
TMS client).

This is a provider substitution only. Everything the PRD actually cares about
is preserved exactly:
- A tool-calling loop with the same four outcome tools (`reschedule`,
  `correct_address`, `landmark`, `switch_prepaid`), converted at request time
  from Anthropic-style `input_schema` into Gemini's `functionDeclarations`
  schema (`app/agent/llm.py::_convert_tools`).
- The same system prompt, few-shot examples, and conversation history,
  reshaped into Gemini's `contents`/`system_instruction` request shape.
- The same safety boundary: Gemini only ever gets to call one of the four
  tools or return text; it has no path to a refund/discount, and every
  outbound message (tool-confirmation or free text) still passes through
  `app/safety/no_promise.py` before being sent.

## Model: `gemini-helium`, with a fallback chain

Picked from the full current model catalog (Gemini 4/Helium/Carbon/Neon,
Gemini 3.x, specialized models) against what this agent actually needs:

- High **volume**: every inbound customer message triggers one call.
- Low **latency**: this is a live chat, not a batch job.
- Reliable **structured tool calling** across four fixed schemas, not deep
  multi-step reasoning.
- Reasonable **cost per rescued shipment** (G1 metric) — the model is a
  significant share of per-conversation cost at this volume.

**`gemini-helium`** is described as "best-in-class intelligence with speed
and efficiency for high-volume workloads, parallel subagents, and complex
everyday tasks" — this is a closer match to a high-volume, moderate-complexity
conversational agent than the flagship reasoning models (Carbon/Neon), which
are built for deep multi-step software-engineering/science work this agent
doesn't need and would pay a latency/cost premium for.

Verified live against the real API key: `gemini-helium` returns 200 and
correctly resolves tool calls (confirmed end-to-end: a message like "try
again tomorrow evening" is parsed into `reschedule(day_offset=1,
slot="evening")`, written back to the TMS sandbox, and the conversation is
marked resolved).

### Fallback chain

Model availability can vary by API key/tier, and Google's own model catalog
shows models being deprecated and auto-rerouted over time (e.g.
`gemini-2.0-flash`, this project's first choice before the current catalog
was checked, is already shut down). Rather than hard-depend on one model
name, `app/agent/llm.py::call_gemini` tries `settings.GEMINI_MODEL` first,
then falls through `MODEL_FALLBACK_CHAIN` in order on a 400/404 ("model not
found/unsupported") response only — a genuine content or auth error is not
swallowed:

1. `gemini-helium` — primary (see above).
2. `gemini-3.8-flash` — previous-generation stable Flash model, still built
   for agentic/tool-calling workflows, if Helium is ever unavailable to this
   key.
3. `gemini-3.5-flash-lite` — fastest, cheapest stable 3.5 model, for
   high-throughput execution if both of the above are unavailable.
4. `gemini-3.1-flash-lite` — last-resort stable fallback.

This keeps the agent degrading to a weaker-but-working model instead of
failing outright if a specific model is retired or gated, without the
operator needing to notice and redeploy first.

Configure the primary model via `GEMINI_MODEL` in `.env` (default
`gemini-helium`); the fallback chain itself is not currently user-configurable.
