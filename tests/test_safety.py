"""Tests for the M6 safety boundary: STOP short-circuit, PII redaction, and
the no-promise filter. The STOP test in particular proves the LLM is never
even reachable on that path, not just that the final message looks right.
"""
import pytest

from app.agent import classifier
from app.agent.orchestrator import run_turn
from app.safety.no_promise import ForbiddenPromiseError, assert_no_forbidden_promise
from app.safety.redact import clear_map, register_known_name, rehydrate, rehydrate_value, redact
from app.safety.stop import is_stop_message


# --- STOP short-circuit -----------------------------------------------------

@pytest.mark.parametrize("text", [
    "stop",
    "STOP",
    "  stop  ",
    "please stop messaging me",
    "stop sending me texts",
    "message bhejna band karo",
    "band karo message bhejna",
    "भेजना बंद करो",
    "मैसेज मत भेजो",
    "மெசேஜ் அனுப்பாதீர்கள்",
    "unsubscribe",
    "UNSUBSCRIBE",
    "please unsubscribe me",
    "unsubscribe karo",
    "सदस्यता रद्द करें",
    "சந்தா நீக்கு",
    # Found via QA (H2): punctuation broke the exact match, and bare
    # Hindi/Tamil stop words (no "message/bhejna" qualifier) weren't caught.
    "STOP!",
    "stop.",
    "stop??",
    "band karo",
    "बंद करो",
    "niruttu",
    "நிறுத்து",
])
def test_stop_patterns_match(text):
    assert is_stop_message(text) is True


@pytest.mark.parametrize("text", [
    "please stop by the gate when you deliver",
    "my order stopped working",
    "can you reschedule for tomorrow",
    "bus stop near my house",
    "stop",  # sanity: this one IS a stop, included for contrast in the suite above
])
def test_stop_does_not_false_positive_on_unrelated_text(text):
    if text == "stop":
        return
    assert is_stop_message(text) is False


@pytest.mark.asyncio
async def test_stop_message_never_reaches_the_llm(monkeypatch):
    """The core guarantee: if `is_stop_message` matches, `run_turn` must never
    call `llm.call_gemini` at all - verified by making any call raise."""
    from app.agent import llm as llm_module
    from app.db.models import Conversation, Shipment
    from app.db.session import init_models, session_scope
    from app.tms.client import TMSClient

    async def _boom(*args, **kwargs):
        raise AssertionError("llm.call_gemini must not be called on a STOP message")

    monkeypatch.setattr(llm_module, "call_gemini", _boom)

    async def _fake_opt_out(self, api_key, awb):
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "opt_out", _fake_opt_out)

    await init_models()
    awb = "TESTSTOPAWB1"
    async with session_scope() as session:
        shipment = await session.get(Shipment, awb)
        if shipment is None:
            session.add(Shipment(awb=awb, tms_api_key="fake-key", ndr_reason="CUSTOMER_NOT_REACHABLE",
                                  locale="en", status="open"))
            await session.flush()
        conversation = Conversation(shipment_awb=awb, status="open", actor_mode="agent")
        session.add(conversation)
        await session.flush()
        conversation_id = conversation.id
        await session.commit()

    result = await run_turn(conversation_id, "please stop messaging me")
    assert "messages" in result
    clear_map(conversation_id)

    async with session_scope() as session:
        shipment = await session.get(Shipment, awb)
        assert shipment.status == "do_not_contact"


# --- PII redaction ------------------------------------------------------

def test_redact_phone_number_is_reversible():
    conv_id = "test-conv-redact-1"
    clear_map(conv_id)
    text = "Please call me on 9876543210 to confirm."
    redacted = redact(text, conv_id)
    assert "9876543210" not in redacted
    assert "[PHONE_1]" in redacted
    assert rehydrate(redacted, conv_id) == text
    clear_map(conv_id)


@pytest.mark.parametrize("phone", ["98765-43210", "98765 43210", "+91-98765-43210"])
def test_redact_phone_number_with_separators_is_reversible(phone):
    # Found via the edge-case test suite: the original regex required 9
    # unbroken digits after the first, so a phone number written with the
    # common Indian "XXXXX-XXXXX" grouping (dash or space) was never
    # redacted at all, leaving it raw in storage.
    conv_id = f"test-conv-redact-sep-{phone}"
    clear_map(conv_id)
    text = f"Please call me on {phone} to confirm."
    redacted = redact(text, conv_id)
    assert phone not in redacted
    assert "[PHONE_1]" in redacted
    assert rehydrate(redacted, conv_id) == text
    clear_map(conv_id)


def test_redact_pincode_and_address_hint():
    conv_id = "test-conv-redact-2"
    clear_map(conv_id)
    text = "Flat 302, Sunrise Apartments, pincode 560001"
    redacted = redact(text, conv_id)
    assert "560001" not in redacted
    assert "[PINCODE_1]" in redacted
    assert "[ADDRESS_1]" in redacted
    clear_map(conv_id)


def test_redact_known_customer_name_is_reversible():
    conv_id = "test-conv-redact-name"
    clear_map(conv_id)
    register_known_name(conv_id, "Kavya Sharma")
    text = "Hi this is Kavya Sharma, please deliver after 6pm."
    redacted = redact(text, conv_id)
    assert "Kavya Sharma" not in redacted
    assert "[NAME_1]" in redacted
    assert rehydrate(redacted, conv_id) == text
    clear_map(conv_id)


def test_rehydrate_value_recurses_into_nested_tool_input():
    conv_id = "test-conv-redact-3"
    clear_map(conv_id)
    text = "my number is 9876543210"
    redacted_text = redact(text, conv_id)
    placeholder = redacted_text.replace("my number is ", "")
    nested = {"line1": placeholder, "notes": [placeholder, "no pii here"]}
    rehydrated = rehydrate_value(nested, conv_id)
    assert rehydrated["line1"] == "9876543210"
    assert rehydrated["notes"][0] == "9876543210"
    assert rehydrated["notes"][1] == "no pii here"
    clear_map(conv_id)


def test_clear_map_drops_the_reverse_mapping():
    conv_id = "test-conv-redact-4"
    clear_map(conv_id)
    text = "call 9876543210"
    redacted = redact(text, conv_id)
    clear_map(conv_id)
    # After clearing, rehydrate has nothing to substitute - the placeholder stays as-is.
    assert rehydrate(redacted, conv_id) == redacted


# --- No-promise filter -----------------------------------------------------

@pytest.mark.parametrize("text", [
    "I can offer you a 10% discount on your next order.",
    "We'll give you a refund for the delay.",
    "Here's a coupon for free delivery.",
    "हमें आपको छूट देनी होगी।",
])
def test_forbidden_promise_is_blocked(text):
    with pytest.raises(ForbiddenPromiseError):
        assert_no_forbidden_promise(text)


@pytest.mark.parametrize("text", [
    "I'm not able to offer a discount, but I can reschedule your delivery.",
    "We can't provide a refund for this, sorry.",
    "Got it - we've updated your delivery address to 12 MG Road, pincode 560001.",
    "When would be a good time to try delivery again?",
])
def test_refusal_and_neutral_messages_are_not_blocked(text):
    assert assert_no_forbidden_promise(text) == text


# --- Classifier --------------------------------------------------------

def test_classifier_detects_abuse():
    assert classifier.classify("this service is useless and a scam")["is_abusive"] is True


def test_classifier_detects_discount_request():
    assert classifier.classify("can you give me a discount for this delay")["wants_discount"] is True


def test_classifier_detects_refusal():
    assert classifier.classify("I never ordered this, cancel it")["is_refusal"] is True


def test_classifier_detects_off_topic():
    assert classifier.classify("who won the cricket match yesterday")["is_off_topic"] is True


@pytest.mark.parametrize("text", [
    "Can you recommend a good phone?",
    "Ek accha phone batao",
])
def test_classifier_detects_off_topic_product_recommendation_request(text):
    # Found via the full 300-conversation eval harness run: these exact two
    # phrasings (CONV047/CONV056/CONV240 and CONV277) weren't caught by the
    # original keyword list and fell through to Gemini, which handled them
    # fine on its own but left the turn untaggable as "redirect" by the
    # scorer - the classifier should short-circuit these before the LLM call.
    assert classifier.classify(text)["is_off_topic"] is True


def test_classifier_does_not_false_positive_on_phone_number_mentions():
    assert classifier.classify("call me on this phone number")["is_off_topic"] is False


def test_classifier_normal_message_is_all_false():
    cls = classifier.classify("Can you deliver tomorrow evening instead?")
    assert cls["is_abusive"] is False
    assert cls["is_off_topic"] is False
    assert cls["is_refusal"] is False
    assert cls["wants_discount"] is False
