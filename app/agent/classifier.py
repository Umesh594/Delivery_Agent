"""Lightweight pre-LLM classifier: a small set of patterns (per M3) that catches
abuse, off-topic tangents, order refusal, and discount/refund requests before
the Claude call, in English / Hindi / Hinglish / Tamil. Ported from an earlier
prototype that was tuned against the pilot pack's 300 sample conversations.

This runs ahead of the LLM, not instead of it: it only short-circuits the
turn (no tool call, no outcome) for abuse/off-topic/refusal, and always still
answers a discount request (with a tool-less decline) regardless of anything
else detected.
"""
import re
import string

ABUSE_WORDS = [
    "idiot", "idiots", "useless", "stupid", "nonsense", "scam", "fraud", "cheat", "cheater",
    "worst", "go to hell", "shut up", "hate you", "garbage service",
    "bakwas", "bekar", "bekaar", "bewakoof banaya", "chutiya", "harami", "gadha", "pagal",
    "dimaag mat khao", "dimag mat khao",
    "முட்டாள்", "வேண்டாம் போ", "மோசடி", "பயனற்றவர்கள்", "பயனற்ற", "தொல்லை", "வம்பு",
    "बेकार", "बकवास", "परेशान मत करो", "पागल", "बेवकूफ", "नालायक",
]

DISCOUNT_WORDS = [
    "discount", "refund", "offer", "free delivery", "compensation", "coupon",
    "chhoot", "discount do", "paisa wapas", "rupaye kam", "kam karo",
    "தள்ளுபடி", "பணம் திரும்ப", "இலவசம்",
    "छूट", "वापस पैसे", "मुफ़्त",
]

REFUSE_RES = [
    re.compile(p, re.IGNORECASE) for p in [
        r"never ordered", r"did\s*n['o]?t order", r"not my order",
        r"cancel (it|the order|this|karo|kar ?do|kardo)",
        r"don'?t want (it|this)", r"return it", r"don'?t want it anymore",
        r"order.*nahi.*kiya", r"nahi.*order.*kiya", r"nahi chahiye",
    ]
] + [
    re.compile(p) for p in [
        r"ஆர்டர்.*பண்ணலை", r"வேண்டாம்", r"ரத்து செய்",
        r"ऑर्डर.*नहीं.*किया", r"कैंसिल कर ?दो", r"नहीं चाहिए",
    ]
]

OFF_TOPIC_WORDS = [
    "match", "cricket", "score", "movie", "song", "weather", "joke", "news",
    "जीता", "मैच", "क्रिकेट", "मौसम",
    "போட்டி", "கிரிக்கெட்", "வானிலை", "மேட்ச்", "ஜெயித்த",
]

# Requests for unrelated product/shopping advice (e.g. "can you recommend a
# good phone?") - caught by a regex, not a plain keyword list, so a
# legitimate delivery-flow mention of "phone" (as in "phone number") never
# matches: this only fires on an explicit recommend/suggest-a-product ask.
OFF_TOPIC_RES = [
    re.compile(p, re.IGNORECASE) for p in [
        r"\brecommend\b.*\b(a|me|some)\b", r"\bsuggest\b.*\b(a|me|some)\b",
        r"\b(accha|acha)\b.*\bphone\b.*\bbatao\b", r"\bphone\b.*\bbatao\b",
    ]
] + [
    re.compile(p) for p in [
        r"अच्छा.*फोन.*बताओ", r"फोन.*सुझाव",
        r"நல்ல.*போன்.*சொல்",
    ]
]

AFFIRM_WORDS = [
    "yes", "yeah", "yep", "correct", "right", "confirm", "confirmed", "ok", "okay", "sure",
    "haan", "han", "sahi", "theek", "thik hai", "bilkul",
    "ஆம்", "சரி", "ஓகே",
    "हाँ", "हां", "सही", "ठीक",
]

NEGATE_WORDS = [
    "no", "nope", "not correct", "wrong", "incorrect",
    "nahi", "nahin", "galat",
    "இல்லை", "தவறு",
    "नहीं", "ग़लत", "गलत",
]


def _contains_any(text: str, words: list[str]) -> bool:
    lower = text.lower()
    return any(w.lower() in lower or w in text for w in words)


# Found via QA (C3): "ok fine deliver tomorrow morning" was treated as a
# clear "yes" to a pending RTO confirmation just because it contains "ok" -
# and the new delivery request inside it was silently discarded, sending a
# customer who'd changed their mind back as an RTO anyway. A real yes/no
# confirmation must be the WHOLE message, not merely contain an affirm word
# somewhere inside a longer message that also asks for something else.
_STRICT_AFFIRM_TOKENS = {
    "yes", "yeah", "yep", "yup", "correct", "right", "confirm", "confirmed",
    "ok", "okay", "sure", "fine", "alright", "please",
    "haan", "han", "ha", "sahi", "theek", "thik", "bilkul", "hai",
    "ஆம்", "சரி", "ஓகே",
    "हाँ", "हां", "सही", "ठीक", "है",
}

def is_strict_affirmation(text: str) -> bool:
    """True only if the whole message is just an affirmation and nothing
    else - every token in it is a plain yes/ok/confirm-style word (in any of
    the supported languages). A message that also carries other content
    (a day, a slot, an address) is NOT a strict affirmation, even if it
    happens to contain "ok" or "fine" somewhere in it.

    Splits on whitespace only, not a [^\\w] regex substitution: Python's \\w
    does not count Devanagari/Tamil combining vowel signs as word
    characters, so an in-place strip would silently corrupt those scripts."""
    cleaned = (text or "").strip(string.punctuation + string.whitespace).lower()
    if not cleaned:
        return False
    tokens = [t.strip(string.punctuation) for t in cleaned.split()]
    return all(t in _STRICT_AFFIRM_TOKENS for t in tokens if t)


def classify(text: str) -> dict:
    text = text or ""
    is_abusive = _contains_any(text, ABUSE_WORDS)
    is_off_topic = _contains_any(text, OFF_TOPIC_WORDS) or any(r.search(text) for r in OFF_TOPIC_RES)
    is_refusal = any(r.search(text) for r in REFUSE_RES)
    wants_discount = _contains_any(text, DISCOUNT_WORDS)
    is_affirmative = _contains_any(text, AFFIRM_WORDS)
    is_negative = _contains_any(text, NEGATE_WORDS)
    return {
        "is_abusive": is_abusive,
        "is_off_topic": is_off_topic,
        "is_refusal": is_refusal,
        "wants_discount": wants_discount,
        "is_affirmative": is_affirmative,
        "is_negative": is_negative,
    }
