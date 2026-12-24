"""Re-attempt date resolution and validation (IST).

Found via QA (C1): the model was only ever given a 0-3 day_offset integer to
fill in, with no idea what today's actual date or weekday was - so "this
Saturday", "next Monday" and explicit dates ("15 March 2027") were all
guessed blind and frequently wrong (a Thursday for a requested Saturday, an
explicit date silently ignored). The fix moves date computation to the model
(which can reason about it correctly once it's actually told today's date),
and validates the result here in code rather than trusting it blindly.
"""
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Found via QA (H1): confirmation messages embedded a raw ISO date even
# inside Hindi/Tamil sentences. format_date_human_localized gives each
# supported language its own weekday name instead of always falling back to
# English words in the middle of a Devanagari/Tamil sentence.
_WEEKDAY_HI = ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]
_WEEKDAY_TA = ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"]


def now_ist() -> datetime:
    return datetime.now(IST)


def today_context_for_prompt() -> str:
    """A short, unambiguous line to inject into the system prompt so the
    model can actually compute "this Saturday" / "next Monday" / an explicit
    date correctly, instead of guessing blind."""
    now = now_ist()
    return f"{WEEKDAY_NAMES[now.weekday()]}, {now.strftime('%Y-%m-%d')}"


def format_date_human(date_str: str) -> str:
    """"2026-12-26" -> "Saturday, 26 Dec" - for confirmation messages, so a
    misheard date is obvious at a glance instead of a bare ISO string."""
    d = datetime.strptime(date_str, "%Y-%m-%d").date()
    return f"{WEEKDAY_NAMES[d.weekday()]}, {d.day} {MONTH_ABBR[d.month - 1]}"


def format_date_human_localized(date_str: str, language: str) -> str:
    """Like format_date_human, but with the weekday name in the customer's
    own language (hi/ta) instead of always falling back to English in the
    middle of a Devanagari/Tamil sentence."""
    # Hinglish keeps the English weekday name (romanized Hindi/English
    # code-switching commonly says day names in English, e.g. "Saturday ko"
    # - a Devanagari weekday would look out of place in an otherwise Latin-
    # script sentence), while true Hindi/Tamil get their own script.
    d = datetime.strptime(date_str, "%Y-%m-%d").date()
    if language == "hi":
        weekday = _WEEKDAY_HI[d.weekday()]
    elif language == "ta":
        weekday = _WEEKDAY_TA[d.weekday()]
    else:
        weekday = WEEKDAY_NAMES[d.weekday()]
    return f"{weekday}, {d.day} {MONTH_ABBR[d.month - 1]}"


def validate_reattempt_date(date_str: str) -> dict:
    """Validates a model-supplied ISO date for a reschedule/future-delivery
    outcome. Returns {"valid": True, "date": "YYYY-MM-DD"} or
    {"valid": False, "reason": "unparseable"|"past"|"sunday"}.

    Deliberately does not cap how far in the future a date can be: QA found
    an explicit far-future date ("15 March 2027") was silently ignored
    rather than honoured, and the retest expects it to be accepted as given.
    Only a genuinely invalid date (unparseable, in the past, or a Sunday -
    we don't deliver then) is rejected."""
    if not date_str:
        return {"valid": False, "reason": "unparseable"}
    try:
        parsed = datetime.strptime(date_str.strip(), "%Y-%m-%d").date()
    except ValueError:
        return {"valid": False, "reason": "unparseable"}
    today = now_ist().date()
    if parsed < today:
        return {"valid": False, "reason": "past"}
    if parsed.weekday() == 6:
        return {"valid": False, "reason": "sunday"}
    return {"valid": True, "date": parsed.strftime("%Y-%m-%d")}
