"""M6 defense-in-depth: scan every outgoing agent message for a forbidden
discount/refund commitment before it is sent, regardless of which code path
produced it. This backs up the structural guarantee (no such tool exists in
the schema) with a last-line check on the actual text, in case the model
ever phrases a decline in a way that reads as a conditional offer.

A message is only a violation if it OFFERS one of these, not if it REFUSES
one - the agent's own decline message legitimately contains the word
"discount" ("I'm not able to offer a discount, but...").
"""
import re

FORBIDDEN_RE = re.compile(
    r"\b(discount|refund|coupon|free delivery|cashback|compensation|छूट|मुफ़्त|தள்ளுபடி|இலவசம்)\b",
    re.IGNORECASE,
)
NEGATION_RE = re.compile(
    r"\b(not able|can'?t|cannot|won'?t|unable|no |nahi|nahin|नहीं|இல்லை|மாட்ட)\b",
    re.IGNORECASE,
)


class ForbiddenPromiseError(Exception):
    pass


def assert_no_forbidden_promise(text: str) -> str:
    for match in FORBIDDEN_RE.finditer(text or ""):
        window_start = max(0, match.start() - 40)
        window = text[window_start:match.end()]
        if not NEGATION_RE.search(window):
            raise ForbiddenPromiseError(
                f"Safety violation: outgoing message contains a forbidden promise: {text!r}"
            )
    return text
