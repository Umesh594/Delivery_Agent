"""Pre-LLM STOP/unsubscribe short-circuit (M6). If an inbound message matches
any of these patterns, the orchestrator must skip the Claude call entirely,
send an opt-out confirmation, and set do_not_contact on the shipment - so an
opt-out can never be argued around by a jailbreak-style message buried in an
otherwise normal-looking turn.

Found via QA (H2): "STOP!" (with punctuation) and bare Hindi/Tamil stop words
("band karo" in Devanagari with no "message" qualifier; Tamil "niruttu")
were not being caught at all - the exact-match check only tolerated
surrounding whitespace, not punctuation, and the phrase patterns all
required a "message/bhejna" qualifier word that a bare stop word doesn't
have. Fixed by normalising punctuation away before matching, and adding the
bare forms as their own exact-equivalent patterns.
"""
import re
import string
import unicodedata

_STOP_EXACT_RE = re.compile(r"^(stop|unsubscribe|band\s*karo|बंद\s*करो|रुक\s*जाओ|niruttu|நிறுத்து)$", re.IGNORECASE)

_STOP_PHRASE_RES = [
    re.compile(r"\bstop\b.*(sending|messag|bhejna|contact)", re.IGNORECASE),
    re.compile(r"\b(bhejna|message bhejna)\b.*\bband\b", re.IGNORECASE),
    re.compile(r"band karo.*(message|bhejna)|message.*band karo", re.IGNORECASE),
    re.compile(r"भेजना बंद करो|मैसेज मत भेजो|संपर्क मत करो"),
    re.compile(r"மெசேஜ் அனுப்பாதீர்கள்|தொடர்பு கொள்ள வேண்டாம்"),
    # "unsubscribe" and its Hindi/Hinglish/Tamil equivalents.
    re.compile(r"\bunsubscribe\b", re.IGNORECASE),
    re.compile(r"unsubscribe\s*(karo|kar\s*do|kardo)|subscription\s*(band|hatao|cancel)\s*karo", re.IGNORECASE),
    re.compile(r"सदस्यता\s*रद्द\s*करें|सदस्यता\s*समाप्त\s*करें|सब्सक्रिप्शन\s*(हटाओ|रद्द)"),
    re.compile(r"குழுவிலக்கு|சந்தா\s*நீக்கு|சந்தாவை\s*ரத்து\s*செய்"),
]

# Edge punctuation/whitespace stripped before matching, so "STOP!", "stop.",
# "stop??" all normalise down to the bare word the exact-match regex expects.
# Trimmed from the edges only, never substituted through the whole string:
# Python's \w (and any [^\w] substitution) does not count Devanagari/Tamil
# combining vowel signs as word characters, so an in-place regex strip was
# silently corrupting those scripts mid-word (found while adding the bare
# Tamil "நிறுத்து" / Hindi "बंद करो" cases below).
_STRIP_CHARS = string.punctuation + string.whitespace + "।॥"


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    return text.strip(_STRIP_CHARS)


def is_stop_message(text: str) -> bool:
    text = text or ""
    normalized = _normalize(text)
    if _STOP_EXACT_RE.match(normalized):
        return True
    return any(r.search(text) for r in _STOP_PHRASE_RES)
