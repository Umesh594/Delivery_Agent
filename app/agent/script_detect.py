"""A safety net against one observed Gemini failure mode, found via manual
testing of the chat UI: the system prompt already instructs Gemini to match
the customer's language/script, but a model can still ignore an instruction -
in the real transcript, the customer wrote only in English and Gemini
replied in Hinglish ("Kab karwa dein re-attempt?..."), likely few-shot
leakage from the Hindi/Hinglish examples in the prompt. This catches the
mismatch after the fact instead of trusting the instruction blindly.

Two checks, since the leak can show up either way:
- Devanagari/Tamil Unicode characters appearing in a reply to a customer
  writing in Latin script at all (English or Hinglish).
- Hinglish/Hindi function words (romanized, so plain Unicode script
  detection can't see them) appearing in a reply to a customer who used none
  - only flagged once there are at least two distinct matches, so one
  incidental token (a brand name, "haan" as a stray acknowledgement) doesn't
  trip it.
"""
import re

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")

# Common Hindi/Hinglish function words, romanized - the kind of word that
# shows up in almost any Hinglish sentence regardless of topic, and almost
# never in genuine English prose.
_HINGLISH_WORDS = [
    "kab", "kya", "kaise", "kyun", "kyu", "karo", "kijiye", "chahiye",
    "aap", "aapka", "aapke", "hum", "humein", "mujhe", "theek", "thik",
    "sakte", "sakta", "sakti", "karenge", "dein", "dijiye", "wala", "wali",
    "abhi", "parso", "subah", "shaam", "dopahar", "nahi", "nahin", "hai",
    "hain", "bhi", "humne", "humari", "aapki", "karna", "karni",
]
_HINGLISH_RES = [re.compile(rf"\b{w}\b", re.IGNORECASE) for w in _HINGLISH_WORDS]


def has_devanagari_or_tamil(text: str) -> bool:
    return bool(_DEVANAGARI_RE.search(text or "") or _TAMIL_RE.search(text or ""))


def _hinglish_word_count(text: str) -> int:
    text = text or ""
    return sum(1 for r in _HINGLISH_RES if r.search(text))


def is_plain_latin_script(text: str) -> bool:
    """True if text has no Devanagari/Tamil characters at all (English or
    Hinglish, both romanized)."""
    return not has_devanagari_or_tamil(text)


def infer_language(text: str, fallback: str) -> str:
    """Found via the edge-case suite: a customer who opened in Hindi later
    wrote "actually just speak English please, tomorrow morning is fine" -
    Gemini's own reply correctly switched to English, but the deterministic
    tool-confirmation templates (reschedule/correct_address/etc.) still used
    the shipment's original, never-updated locale and replied in Hindi
    anyway. This infers the language actually in use from the customer's own
    current message, so those templates can track a mid-conversation switch
    too, instead of only Gemini's own free-text replies.

    Conservative on purpose: a bare pincode, a one-word "ok", or any other
    short/ambiguous message isn't evidence of a language switch - only a
    message with real sentence-level content in a different script/style
    changes the active language; anything else keeps the current one."""
    text = text or ""
    if _TAMIL_RE.search(text):
        return "ta"
    if _DEVANAGARI_RE.search(text):
        return "hi"
    hinglish_hits = _hinglish_word_count(text)
    if hinglish_hits >= 2:
        return "hinglish"
    alpha_words = re.findall(r"[A-Za-z]{2,}", text)
    if hinglish_hits == 0 and len(alpha_words) >= 4:
        return "en"
    return fallback


def reply_script_mismatch(customer_text: str, reply_text: str) -> bool:
    """True for the failure modes seen in testing: the customer is clearly
    writing in plain English (no Devanagari/Tamil script, no Hinglish
    marker words), but the generated reply switched to Devanagari/Tamil or
    to Hinglish anyway."""
    if not is_plain_latin_script(customer_text):
        return False
    if _hinglish_word_count(customer_text) > 0:
        return False  # customer is already code-switching; matching isn't a bug
    if has_devanagari_or_tamil(reply_text):
        return True
    return _hinglish_word_count(reply_text) >= 2
