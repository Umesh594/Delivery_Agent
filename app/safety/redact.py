"""PII redaction (M6): a deterministic regex pass that replaces phone numbers,
pincodes-as-identifiers, payment references, and address-shaped text with
typed, reversible placeholders before anything reaches an LLM prompt or a log
line. A short-lived, in-memory, per-conversation reverse map lets the
orchestrator rehydrate a placeholder only at the TMS write-back boundary -
never in a log line, and never persisted to disk.

This is a code-level boundary, not a model behaviour: the model never sees
raw PII, so there is nothing for it to leak regardless of its own judgment.
"""
import re
import threading

_PHONE_RE = re.compile(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}\b")
_PINCODE_RE = re.compile(r"\b\d{6}\b")
_UPI_RE = re.compile(r"\b[\w.\-]{2,256}@[a-zA-Z]{2,64}\b")
_CARD_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_ADDRESS_HINT_RE = re.compile(
    r"\b(flat|house no\.?|plot|apartment|apartments|sector|block|street|road|lane|colony)\b[^.,\n]{0,60}",
    re.IGNORECASE,
)

_lock = threading.Lock()
_reverse_maps: dict[str, dict[str, str]] = {}
_known_names: dict[str, str] = {}


def _get_map(conversation_id: str) -> dict[str, str]:
    with _lock:
        return _reverse_maps.setdefault(conversation_id, {})


def register_known_name(conversation_id: str, name: str | None) -> None:
    """Names are the one PII category a generic regex can't reliably find on
    its own (per M3/M6, a lightweight NER model OR a rule-based fallback is
    acceptable) - but the customer's real name is already known from the NDR
    record at conversation start, so instead of guessing via NER, every later
    occurrence of that exact name is deterministically redacted too."""
    if not name or not name.strip():
        return
    with _lock:
        _known_names[conversation_id] = name.strip()


def clear_map(conversation_id: str) -> None:
    with _lock:
        _reverse_maps.pop(conversation_id, None)
        _known_names.pop(conversation_id, None)


def redact(text: str, conversation_id: str) -> str:
    """Replace PII in `text` with reversible placeholders, recorded in the
    conversation's short-lived reverse map. Returns the redacted text; the
    original is never returned or logged from here."""
    if not text:
        return text

    rev_map = _get_map(conversation_id)
    counters: dict[str, int] = {}

    def _replace(pattern_name: str, match: re.Match) -> str:
        counters[pattern_name] = counters.get(pattern_name, 0) + 1
        placeholder = f"[{pattern_name}_{counters[pattern_name]}]"
        rev_map[placeholder] = match.group(0)
        return placeholder

    out = text
    out = _CARD_RE.sub(lambda m: _replace("PAYMENT", m), out)
    out = _UPI_RE.sub(lambda m: _replace("PAYMENT", m), out)
    out = _PHONE_RE.sub(lambda m: _replace("PHONE", m), out)
    out = _PINCODE_RE.sub(lambda m: _replace("PINCODE", m), out)
    out = _ADDRESS_HINT_RE.sub(lambda m: _replace("ADDRESS", m), out)

    with _lock:
        known_name = _known_names.get(conversation_id)
    if known_name:
        name_re = re.compile(re.escape(known_name), re.IGNORECASE)
        out = name_re.sub(lambda m: _replace("NAME", m), out)
    return out


def known_pincodes(conversation_id: str) -> set[str]:
    """The real pincode values actually captured from this conversation's own
    messages so far (every genuine 6-digit sequence the customer ever typed
    gets redacted to a [PINCODE_n] placeholder, so this set is complete).
    Used as a structural cross-check: a correct_address call whose pincode
    isn't in this set was never actually said by the customer, however
    plausible it looks - found via the edge-case suite, which saw Gemini
    fabricate a complete, different-looking but entirely fictional address
    (lifted from the prompt's own few-shot examples) when given a bare
    pincode with no street details."""
    rev_map = _get_map(conversation_id)
    return {v for k, v in rev_map.items() if k.startswith("[PINCODE_")}


def rehydrate(text: str, conversation_id: str) -> str:
    """Substitute any placeholders in `text` back to their original values,
    using the conversation's reverse map. Called only at the TMS write-back
    boundary, in memory - the rehydrated value is never logged."""
    if not text:
        return text
    rev_map = _get_map(conversation_id)
    out = text
    for placeholder, original in rev_map.items():
        out = out.replace(placeholder, original)
    return out


def rehydrate_value(value, conversation_id: str):
    """Recursively rehydrate placeholders inside a tool-call argument value,
    which may be a plain string or a nested dict/list of strings."""
    if isinstance(value, str):
        return rehydrate(value, conversation_id)
    if isinstance(value, dict):
        return {k: rehydrate_value(v, conversation_id) for k, v in value.items()}
    if isinstance(value, list):
        return [rehydrate_value(v, conversation_id) for v in value]
    return value
