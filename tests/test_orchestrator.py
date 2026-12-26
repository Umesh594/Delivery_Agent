"""End-to-end orchestrator tests against a real local Postgres, with the LLM
and TMS HTTP layers mocked. Exercises the full tool-calling turn (classify ->
Gemini call -> tool execution -> write-back -> resolution) and the
orchestrator-level half of the idempotency guarantee: a duplicate tool call
must still only hit the TMS once (enforced inside TMSClient.write_back),
while the orchestrator's own timeline still records every attempt.
"""
import uuid
from datetime import timedelta

import pytest

from app.agent import dates as dates_mod
from app.agent import llm as llm_module
from app.agent import script_detect
from app.agent.orchestrator import run_turn, start_conversation
from app.db.models import Shipment, TimelineEvent
from app.db.session import init_models, session_scope
from app.tms.client import TMSClient
from sqlalchemy import select


@pytest.fixture(autouse=True)
async def _ensure_schema():
    await init_models()
    yield


def _gemini_tool_response(name: str, args: dict) -> dict:
    return {
        "candidates": [{
            "content": {"parts": [{"functionCall": {"name": name, "args": args}}]},
            "finishReason": "STOP",
        }],
        "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 10},
    }


def _reschedule_date(min_days_ahead: int = 1) -> str:
    """A future, non-Sunday date that validate_reattempt_date will accept -
    for mocked reschedule tool calls, since the schema now takes a real ISO
    date instead of a 0-3 day_offset integer."""
    today = dates_mod.now_ist().date()
    offset = min_days_ahead
    while True:
        candidate = today + timedelta(days=offset)
        if candidate.weekday() != 6:
            return candidate.strftime("%Y-%m-%d")
        offset += 1


async def _seed_shipment_and_conversation(monkeypatch, awb: str, language: str = "en") -> str:
    async def _fake_get_ndr(self, api_key, awb_arg):
        return {
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "brand": "TestBrand",
            "customer": {"preferred_language": language},
        }

    monkeypatch.setattr(TMSClient, "get_ndr", _fake_get_ndr)
    result = await start_conversation(awb, "fake-tms-key")
    return result["conversation_id"]


@pytest.mark.asyncio
async def test_reschedule_tool_call_resolves_conversation(monkeypatch):
    awb = f"TESTORCH{uuid.uuid4().hex[:8].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    write_calls = []

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        if is_write:
            write_calls.append(path)
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        return _gemini_tool_response("reschedule", {"date": _reschedule_date(), "slot": "evening"})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    result = await run_turn(conversation_id, "Can you try again tomorrow evening")
    assert "re-attempt" in result["messages"][0]["text"]
    assert len(write_calls) == 1

    async with session_scope() as session:
        from app.db.models import Conversation
        conv = await session.get(Conversation, conversation_id)
        assert conv.status == "resolved"
        shipment = await session.get(Shipment, awb)
        assert shipment.status == "resolved"

        events = (await session.execute(
            select(TimelineEvent).where(TimelineEvent.shipment_awb == awb)
        )).scalars().all()
        event_types = [e.event_type for e in events]
        assert "tms_write" in event_types
        assert "tool_call" in event_types


@pytest.mark.asyncio
async def test_no_tool_call_after_conversation_already_resolved(monkeypatch):
    """Found via the full 300-conversation eval harness (CONV210): after a
    switch_prepaid tool call resolves the conversation, the customer's next
    message was a plain "Yes, correct" acknowledgment - but the orchestrator
    still ran a fresh Gemini tool-calling turn for it, and Gemini hallucinated
    a complete fake address and called correct_address with it, writing
    fabricated data to the TMS. Once resolved, a further turn may still ask
    Gemini for a one-off reply (manual testing found a static canned message
    unhelpful), but it must never be offered any tool, so a write is
    structurally impossible regardless of what Gemini returns.
    """
    awb = f"TESTORCH{uuid.uuid4().hex[:8].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    write_calls = []

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        if is_write:
            write_calls.append(path)
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    call_count = {"n": 0}

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        call_count["n"] += 1
        return _gemini_tool_response("switch_prepaid", {})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    await run_turn(conversation_id, "I did not have cash, can I pay online instead?")
    assert call_count["n"] == 1
    assert len(write_calls) == 1

    seen_tools = {"value": "unset"}

    async def _fake_ack_call(system, messages, tools=None, max_tokens=1024):
        seen_tools["value"] = tools
        return {
            "candidates": [{"content": {"parts": [{"text": "All set - nothing more needed here."}]},
                             "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 5},
        }

    monkeypatch.setattr(llm_module, "call_gemini", _fake_ack_call)

    result = await run_turn(conversation_id, "Yes, correct")
    assert result["messages"][0]["text"]
    assert len(write_calls) == 1  # no second TMS write
    assert not seen_tools["value"]  # no tool offered -> no write possible regardless of output

    async with session_scope() as session:
        events = (await session.execute(
            select(TimelineEvent).where(TimelineEvent.shipment_awb == awb)
        )).scalars().all()
        assert sum(1 for e in events if e.event_type == "tool_call") == 1
        assert sum(1 for e in events if e.event_type == "tms_write") == 1


@pytest.mark.asyncio
async def test_duplicate_tool_call_only_hits_tms_once(monkeypatch):
    """Same reschedule request sent twice (e.g. a retried webhook/eval replay)
    must still log a timeline event each time, but only ever reach the TMS
    once - the second write_back() call is suppressed by its own idempotency
    key before any HTTP request is made."""
    awb = f"TESTDUP{uuid.uuid4().hex[:8].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    write_calls = []

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        if is_write:
            write_calls.append(path)
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        return _gemini_tool_response("reschedule", {"date": _reschedule_date(), "slot": "evening"})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    first = await run_turn(conversation_id, "Can you try again tomorrow evening")
    assert len(write_calls) == 1

    # Conversation is already resolved; start a second one for the same
    # shipment/payload to force the orchestrator down the tool-call path
    # again with an identical idempotency key.
    async with session_scope() as session:
        from app.db.models import Conversation
        conv2 = Conversation(shipment_awb=awb, status="open", actor_mode="agent")
        session.add(conv2)
        await session.commit()
        conversation_id_2 = conv2.id

    second = await run_turn(conversation_id_2, "Can you try again tomorrow evening")
    assert len(write_calls) == 1  # still 1: the second write_back() call was suppressed

    async with session_scope() as session:
        events = (await session.execute(
            select(TimelineEvent).where(TimelineEvent.shipment_awb == awb,
                                         TimelineEvent.event_type == "tms_write_duplicate_suppressed")
        )).scalars().all()
        assert len(events) == 1

    assert first["messages"][0]["text"] == second["messages"][0]["text"]


@pytest.mark.asyncio
async def test_correct_address_with_missing_pincode_reprompts_without_writing(monkeypatch):
    """Found via manual UI testing: a customer gave an address with no
    pincode ("hi my address is infonia company trump street jubliee hills"),
    Gemini called correct_address with pincode="", the code wrote the
    incomplete address to the TMS anyway, the real write failed, and the
    customer was shown a confusing generic "I can only help with this
    delivery" message instead of being asked for the pincode."""
    awb = f"TESTPIN{uuid.uuid4().hex[:8].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    write_calls = []

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        if is_write:
            write_calls.append(path)
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        return _gemini_tool_response("correct_address", {"line1": "infonia company trump street jubliee hills", "pincode": ""})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    result = await run_turn(conversation_id, "hi my address is infonia company trump street jubliee hills")
    assert "pincode" in result["messages"][0]["text"].lower()
    assert len(write_calls) == 0  # never written with a blank pincode


@pytest.mark.asyncio
async def test_correct_address_rejects_a_pincode_the_customer_never_gave(monkeypatch):
    """Found via the edge-case suite: a customer sent only a bare pincode
    ("560038") with no street details at all, and Gemini fabricated a
    complete, plausible-looking but entirely fictional address - including a
    DIFFERENT pincode ("411057") lifted from this prompt's own few-shot
    examples, not the one the customer actually sent - and it got written to
    the TMS. The real pincode a correct_address call claims must match one
    the customer actually said in this conversation."""
    awb = f"TESTFAKEPIN{uuid.uuid4().hex[:6].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    write_calls = []

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        if is_write:
            write_calls.append(path)
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        return _gemini_tool_response("correct_address", {
            "line1": "Flat 302, Shanti Apartments, Sector 21", "landmark": "near SBI ATM", "pincode": "411057",
        })

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    # The customer only ever sent a bare pincode - "560038", not "411057".
    result = await run_turn(conversation_id, "560038")
    assert len(write_calls) == 0  # the fabricated pincode must never reach the TMS
    assert "pincode" in result["messages"][0]["text"].lower()

    async with session_scope() as session:
        from app.db.models import Conversation
        conv = await session.get(Conversation, conversation_id)
        assert conv.status == "open"  # not resolved by a rejected fabrication


@pytest.mark.asyncio
async def test_correct_address_rejects_a_fabricated_street_address_even_with_a_real_pincode(monkeypatch):
    """A follow-up finding on the one above: even after the pincode
    cross-check, Gemini separately invented a full, plausible street address
    (building name, sector, landmark) for a customer who only ever sent a
    bare pincode - this time using that customer's own real pincode, so the
    pincode check alone let it through. If the conversation has no
    street-shaped text on record at all, any line1 must be refused too."""
    awb = f"TESTFAKEADDR{uuid.uuid4().hex[:6].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    write_calls = []

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        if is_write:
            write_calls.append(path)
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        return _gemini_tool_response("correct_address", {
            "line1": "Flat 302, Shanti Apartments, Sector 21", "landmark": "near SBI ATM", "pincode": "560038",
        })

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    # The customer only ever sent a bare pincode - no street details at all.
    result = await run_turn(conversation_id, "560038")
    assert len(write_calls) == 0  # the fabricated street address must never reach the TMS
    assert "address" in result["messages"][0]["text"].lower()

    async with session_scope() as session:
        from app.db.models import Conversation
        conv = await session.get(Conversation, conversation_id)
        assert conv.status == "open"  # not resolved by a rejected fabrication


@pytest.mark.asyncio
async def test_correct_address_accepts_the_pincode_the_customer_actually_gave(monkeypatch):
    """The positive case for the above: when Gemini echoes back the
    customer's own real (redacted/rehydrated) pincode, the write must still
    go through normally - the new cross-check isn't just blocking everything."""
    awb = f"TESTREALPIN{uuid.uuid4().hex[:6].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    write_calls = []

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        if is_write:
            write_calls.append(path)
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        return _gemini_tool_response("correct_address", {"line1": "Flat 5, MG Road", "pincode": "560038"})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    result = await run_turn(conversation_id, "my address is Flat 5, MG Road, pincode 560038")
    assert len(write_calls) == 1
    assert "560038" in result["messages"][0]["text"]

    async with session_scope() as session:
        from app.db.models import Conversation
        conv = await session.get(Conversation, conversation_id)
        assert conv.status == "resolved"  # a legitimate write still resolves the conversation


@pytest.mark.asyncio
async def test_mid_conversation_language_switch_updates_deterministic_templates(monkeypatch):
    """Found via the edge-case suite: a conversation opened in Hindi, then the
    customer wrote "actually just speak English please, tomorrow morning is
    fine" - Gemini's own free-text replies correctly switched to English, but
    the deterministic reschedule-confirmation template still used the
    shipment's original, never-updated locale and replied in Hindi anyway."""
    awb = f"TESTLANGSW{uuid.uuid4().hex[:6].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb, language="hi")

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        return _gemini_tool_response("reschedule", {"date": _reschedule_date(), "slot": "morning"})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    result = await run_turn(conversation_id, "actually just speak English please, tomorrow morning is fine")
    text = result["messages"][0]["text"]
    assert not script_detect.has_devanagari_or_tamil(text)
    assert "re-attempt" in text

    async with session_scope() as session:
        shipment = await session.get(Shipment, awb)
        assert shipment.locale == "en"


@pytest.mark.asyncio
async def test_tool_call_response_includes_accompanying_text_for_second_question(monkeypatch):
    """Found via manual UI testing: "morning would be fine, is my address
    clear?" triggered a reschedule tool call, and Gemini's own response also
    answered the address question in the same turn - but the orchestrator
    only ever sent the deterministic tool-confirmation template, silently
    dropping the answer to the second question."""
    awb = f"TESTMULTI{uuid.uuid4().hex[:8].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        return {
            "candidates": [{
                "content": {"parts": [
                    {"text": "Your address is still pending - please share the pincode."},
                    {"functionCall": {"name": "reschedule", "args": {"date": _reschedule_date(), "slot": "morning"}}},
                ]},
                "finishReason": "STOP",
            }],
            "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 15},
        }

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    result = await run_turn(conversation_id, "morning would be fine, is my address clear?")
    text = result["messages"][0]["text"]
    assert "re-attempt" in text  # the deterministic confirmation is still there
    assert "pincode" in text  # and the second question's answer wasn't dropped


@pytest.mark.asyncio
async def test_tool_call_with_no_accompanying_text_still_answers_a_second_question(monkeypatch):
    """Found via the edge-case suite: a different multi-intent phrasing
    ("Tomorrow morning works, but also is my phone number on file correct?")
    still dropped the second question, because this time Gemini's tool-call
    response carried no accompanying text at all - the earlier "append if
    present" fix can't help when there's nothing to append, so a narrow
    one-shot follow-up call is needed."""
    awb = f"TESTMULTI2{uuid.uuid4().hex[:6].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        if tools == []:
            return {
                "candidates": [{
                    "content": {"parts": [{"text": "Yes, the phone number on file is correct."}]},
                    "finishReason": "STOP",
                }],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 8},
            }
        return _gemini_tool_response("reschedule", {"date": _reschedule_date(), "slot": "morning"})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    result = await run_turn(conversation_id, "Tomorrow morning works, but also is my phone number on file correct?")
    text = result["messages"][0]["text"]
    assert "re-attempt" in text  # the deterministic confirmation is still there
    assert "phone number" in text.lower()  # and the second question's answer wasn't dropped


@pytest.mark.asyncio
async def test_followup_question_retries_once_on_script_mismatch_instead_of_discarding(monkeypatch):
    """Found via debugging the test above: the follow-up call for a dropped
    second question can itself answer correctly but in Hinglish (the same
    few-shot leakage seen elsewhere) - that's a good answer in the wrong
    script, not a bad answer, so it should be retried once, not thrown away."""
    awb = f"TESTMULTI3{uuid.uuid4().hex[:6].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    call_count = {"n": 0}

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        call_count["n"] += 1
        if tools == []:
            if call_count["n"] == 2:
                text = "Aapka phone number sahi hai, koi badlav nahi hua."
            else:
                text = "Yes, your phone number on file is correct."
            return {
                "candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 8},
            }
        return _gemini_tool_response("reschedule", {"date": _reschedule_date(), "slot": "morning"})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    result = await run_turn(conversation_id, "Tomorrow morning works, but also is my phone number on file correct?")
    text = result["messages"][0]["text"]
    assert "re-attempt" in text
    assert "phone number" in text.lower()
    assert not script_detect.has_devanagari_or_tamil(text)
    assert call_count["n"] == 3  # main tool call + mismatched follow-up + corrective retry


@pytest.mark.asyncio
async def test_redundant_pincode_reprompt_retries_once_then_calls_the_tool(monkeypatch):
    """Found via the full 300-conversation eval harness: even with the
    system prompt's explicit "trust the placeholder" rule (rule 8), a weaker
    fallback-chain model sometimes still insists the customer never gave a
    pincode and keeps re-asking, when one was already captured earlier in
    this very conversation. One retry with a sharper, concrete reminder
    should get it to call the tool instead of repeating the re-prompt."""
    awb = f"TESTPINRETRY{uuid.uuid4().hex[:6].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    write_calls = []

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        if is_write:
            write_calls.append(path)
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    call_count = {"n": 0}

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        call_count["n"] += 1
        if call_count["n"] == 1:
            return {
                "candidates": [{
                    "content": {"parts": [{"text": "Could you confirm the full 6-digit pincode?"}]},
                    "finishReason": "STOP",
                }],
                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 10},
            }
        return _gemini_tool_response("correct_address", {"line1": "Flat 5, MG Road", "pincode": "560038"})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    result = await run_turn(conversation_id, "my address is Flat 5, MG Road, pincode 560038")
    assert call_count["n"] == 2  # the redundant re-prompt was retried once
    assert len(write_calls) == 1
    assert "560038" in result["messages"][0]["text"]


@pytest.mark.asyncio
async def test_script_mismatch_retries_once_then_falls_back_to_english(monkeypatch):
    """Found via manual UI testing: the customer wrote only in English
    throughout, but Gemini replied in Hindi/Devanagari on one turn (likely
    few-shot leakage) - this should be caught and retried, not sent as-is."""
    awb = f"TESTSCRIPT{uuid.uuid4().hex[:8].upper()}"
    conversation_id = await _seed_shipment_and_conversation(monkeypatch, awb)

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    call_count = {"n": 0}

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        call_count["n"] += 1
        if call_count["n"] == 1:
            text = "Kab karwa dein re-attempt? Aap kal subah theek rahega?"
        else:
            text = "When would you like us to re-attempt delivery - tomorrow morning okay?"
        return {
            "candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 10},
        }

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    result = await run_turn(conversation_id, "ok re-attempt the delivery")
    assert call_count["n"] == 2  # retried once after detecting the mismatch
    text = result["messages"][0]["text"]
    assert "Kab karwa" not in text
    assert "re-attempt delivery" in text


@pytest.mark.asyncio
async def test_brand_config_restricts_tools_and_tone(monkeypatch):
    """G2: a brand's allowed_actions in brand_config actually restricts which
    tools Gemini is offered, and its tone is interpolated into the system
    prompt - not just stored and ignored."""
    from app.agent.brand import seed_brand_configs

    async with session_scope() as session:
        await seed_brand_configs(session)

    awb = f"TESTBRAND{uuid.uuid4().hex[:8].upper()}"

    async def _fake_get_ndr(self, api_key, awb_arg):
        return {
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "brand": "Lenskart Lite",
            "customer": {"preferred_language": "en"},
        }

    monkeypatch.setattr(TMSClient, "get_ndr", _fake_get_ndr)
    result = await start_conversation(awb, "fake-tms-key")
    conversation_id = result["conversation_id"]

    captured = {}

    async def _fake_call_gemini(system, messages, tools=None, max_tokens=1024):
        captured["system"] = system
        captured["tools"] = tools
        return _gemini_tool_response("reschedule", {"date": _reschedule_date(), "slot": "evening"})

    monkeypatch.setattr(llm_module, "call_gemini", _fake_call_gemini)

    async def _fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        return {"ok": True}

    monkeypatch.setattr(TMSClient, "_request", _fake_request)

    await run_turn(conversation_id, "Can you try again tomorrow evening")

    tool_names = {t["name"] for t in captured["tools"]}
    assert tool_names == {"reschedule", "correct_address", "landmark"}  # no switch_prepaid for this brand
    assert "eyewear brand" in captured["system"]
