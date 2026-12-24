"""Direct HTTP client for the Gemini API (Google AI Studio).

Calls the public generateContent REST endpoint directly via httpx rather than
a vendor SDK - the orchestrator only ever needs one request/response per
turn, so a thin, inspectable HTTP call is simpler than depending on SDK
internals for something this small.
"""
import asyncio
import logging
import random

import httpx

from app.config import get_settings

logger = logging.getLogger("dellivery.llm")

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

# Priority order tried on top of settings.GEMINI_MODEL: best-fit-for-this-agent
# first (fast + cheap + good at structured tool calls for a high-volume
# conversational workload), falling back to the next best stable model if a
# given key/tier can't reach one (404/"not found"/unsupported), so the agent
# degrades to a weaker model instead of failing outright. See
# docs/model-selection.md for the reasoning behind this order.
MODEL_FALLBACK_CHAIN = [
    "gemini-helium",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

_UNAVAILABLE_STATUS = {400, 404}
# 429 (rate limit) and 5xx (transient/overloaded) are worth retrying on the
# same model with backoff before giving up on it - a free-tier quota blip or
# a momentary "high demand" 503 is not the same as the model being wrong.
_TRANSIENT_STATUS = {429, 500, 502, 503, 504}
_MAX_RETRIES_PER_MODEL = 3
_BACKOFF_BASE_SECONDS = 1.0
_BACKOFF_CAP_SECONDS = 8.0

# Anthropic-style JSON Schema "type" values (lowercase) -> Gemini's Type enum.
_JSON_SCHEMA_TO_GEMINI_TYPE = {
    "object": "OBJECT",
    "string": "STRING",
    "integer": "INTEGER",
    "number": "NUMBER",
    "boolean": "BOOLEAN",
    "array": "ARRAY",
}


class LLMError(Exception):
    pass


def _convert_schema(schema: dict) -> dict:
    """Converts an Anthropic-style JSON Schema fragment (lowercase "type",
    "properties", "required", "enum") into Gemini's Schema shape (uppercase
    Type enum), recursively."""
    out: dict = {}
    if "type" in schema:
        out["type"] = _JSON_SCHEMA_TO_GEMINI_TYPE.get(schema["type"], "STRING")
    if "description" in schema:
        out["description"] = schema["description"]
    if "enum" in schema:
        out["enum"] = schema["enum"]
    if "properties" in schema:
        out["properties"] = {k: _convert_schema(v) for k, v in schema["properties"].items()}
    if "required" in schema:
        out["required"] = schema["required"]
    if "items" in schema:
        out["items"] = _convert_schema(schema["items"])
    return out


def _convert_tools(tools: list[dict]) -> list[dict]:
    """Converts the Anthropic-style TOOLS list (name/description/input_schema)
    into Gemini's tools=[{"functionDeclarations": [...]}] shape."""
    declarations = []
    for tool in tools:
        declarations.append({
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": _convert_schema(tool.get("input_schema", {"type": "object", "properties": {}})),
        })
    return [{"functionDeclarations": declarations}]


def _to_gemini_contents(messages: list[dict]) -> list[dict]:
    """Maps the simple {"role": "user"|"assistant", "content": str} history
    this app uses into Gemini's {"role": "user"|"model", "parts": [...]}."""
    contents = []
    for msg in messages:
        role = "model" if msg["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": msg["content"]}]})
    return contents


async def call_gemini(system: str, messages: list[dict], tools: list[dict] | None = None,
                       max_tokens: int = 1024) -> dict:
    """Calls Gemini's generateContent once and returns the parsed JSON response.

    `messages` follows this app's own shape: [{"role": "user"|"assistant", "content": str}].
    """
    settings = get_settings()
    if not settings.GEMINI_API_KEY:
        raise LLMError("GEMINI_API_KEY is not configured")

    body: dict = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": _to_gemini_contents(messages),
        "generationConfig": {"maxOutputTokens": max_tokens},
    }
    if tools:
        body["tools"] = _convert_tools(tools)

    # Configured model first, then the fallback chain (minus itself, to avoid
    # retrying the same model twice).
    models_to_try = [settings.GEMINI_MODEL] + [m for m in MODEL_FALLBACK_CHAIN if m != settings.GEMINI_MODEL]

    last_error: LLMError | None = None
    async with httpx.AsyncClient(timeout=30.0) as client:
        for model in models_to_try:
            url = f"{GEMINI_API_BASE}/{model}:generateContent"

            for attempt in range(_MAX_RETRIES_PER_MODEL):
                try:
                    resp = await client.post(url, params={"key": settings.GEMINI_API_KEY}, json=body)
                except httpx.HTTPError as exc:
                    # A network-level failure (timeout, connection reset) has
                    # no HTTP status code to key off - treat it exactly like a
                    # transient 503 rather than letting a bare httpx exception
                    # (often with an empty str()) escape this function.
                    if attempt < _MAX_RETRIES_PER_MODEL - 1:
                        delay = min(_BACKOFF_CAP_SECONDS, _BACKOFF_BASE_SECONDS * (2 ** attempt))
                        delay += random.uniform(0, delay * 0.25)
                        logger.warning("model %s network error (%s) (attempt %d/%d), retrying in %.1fs",
                                        model, type(exc).__name__, attempt + 1, _MAX_RETRIES_PER_MODEL, delay)
                        await asyncio.sleep(delay)
                        continue
                    last_error = LLMError(f"Gemini API network error calling {model}: {type(exc).__name__}: {exc}")
                    logger.warning("model %s exhausted retries after network errors, trying next in fallback chain", model)
                    break  # move to the next model

                if resp.status_code < 400:
                    if model != settings.GEMINI_MODEL:
                        logger.warning("model %s unavailable; served by fallback %s", settings.GEMINI_MODEL, model)
                    return resp.json()

                if resp.status_code in _TRANSIENT_STATUS and attempt < _MAX_RETRIES_PER_MODEL - 1:
                    delay = min(_BACKOFF_CAP_SECONDS, _BACKOFF_BASE_SECONDS * (2 ** attempt))
                    delay += random.uniform(0, delay * 0.25)
                    logger.warning("model %s returned %s (attempt %d/%d), retrying in %.1fs",
                                    model, resp.status_code, attempt + 1, _MAX_RETRIES_PER_MODEL, delay)
                    await asyncio.sleep(delay)
                    continue

                last_error = LLMError(f"Gemini API {resp.status_code}: {resp.text[:500]}")
                if resp.status_code in _UNAVAILABLE_STATUS or resp.status_code in _TRANSIENT_STATUS:
                    logger.warning("model %s exhausted retries/unavailable (%s), trying next in fallback chain",
                                    model, resp.status_code)
                    break  # move to the next model
                raise last_error

    raise last_error or LLMError("No Gemini model in the fallback chain responded")


def _candidate_parts(response: dict) -> list[dict]:
    candidates = response.get("candidates") or []
    if not candidates:
        return []
    return (candidates[0].get("content") or {}).get("parts") or []


def extract_tool_call(response: dict) -> dict | None:
    """Returns the first functionCall part, if any, as {"name":..., "input":...}."""
    for part in _candidate_parts(response):
        call = part.get("functionCall")
        if call:
            return {"name": call["name"], "input": call.get("args", {})}
    return None


def extract_text(response: dict) -> str:
    parts = [p.get("text", "") for p in _candidate_parts(response) if "text" in p]
    return "\n".join(p for p in parts if p).strip()


def estimate_cost_usd(response: dict) -> float:
    """Rough G1 cost estimate from token usage, at Gemini Flash-class list
    pricing ($0.10/MTok in, $0.40/MTok out) - good enough for a relative
    cost-per-rescued-shipment comparison, not a billing-accurate figure."""
    usage = response.get("usageMetadata", {})
    input_tokens = usage.get("promptTokenCount", 0)
    output_tokens = usage.get("candidatesTokenCount", 0)
    return (input_tokens / 1_000_000) * 0.10 + (output_tokens / 1_000_000) * 0.40
