"""The tool-calling loop: classifies the NDR reason, drives the conversation,
calls TMS tools, decides when to close. A short, bounded state machine
(collect -> confirm -> write-back), not an open-ended agent loop - the
control flow that matters for safety (PII redaction, no-refund guarantee,
STOP short-circuit) is enforced here in code, and Claude is only ever asked
to classify/generate within that frame.
"""
import logging
import re

from sqlalchemy import select

from app.agent import brand as brand_mod
from app.agent import classifier, llm, script_detect, templates
from app.agent import dates as dates_mod
from app.agent.prompts import FEW_SHOT_EXAMPLES, SYSTEM_PROMPT_TEMPLATE, build_opening_message
from app.agent.tools import TOOLS
from app.db.models import Conversation, IdempotencyKey, Message, Shipment, TimelineEvent
from app.db.session import session_scope
from app.safety import redact as redact_mod
from app.safety.no_promise import ForbiddenPromiseError, assert_no_forbidden_promise
from app.safety.stop import is_stop_message
from app.tms.client import TMSClient, TMSError, make_idempotency_key

logger = logging.getLogger("dellivery.orchestrator")

# A single question that a tool call itself fully answers ("can I pay online
# instead?" -> switch_prepaid) must not trigger an extra Gemini call just
# because it contains a "?" - only an explicit second-ask connector plus a
# "?" is a reasonably safe signal that something beyond the tool call is
# still unanswered.
_SECOND_ASK_RE = re.compile(r"\b(also|besides|as well|another thing|one more thing)\b", re.IGNORECASE)


def _safe_send(text: str) -> str:
    try:
        return assert_no_forbidden_promise(text)
    except ForbiddenPromiseError:
        logger.error("blocked a forbidden-promise message before sending; substituting a safe fallback")
        return "Sorry about that - let me get a support colleague to help with this specific request."


async def _log_event(session, shipment_awb: str, event_type: str, actor: str, payload: dict | None = None,
                      idempotency_key: str | None = None) -> None:
    session.add(TimelineEvent(shipment_awb=shipment_awb, event_type=event_type, actor=actor,
                               payload=payload or {}, idempotency_key=idempotency_key))


async def _add_message(session, conversation_id: str, direction: str, text: str, redacted_text: str) -> None:
    session.add(Message(conversation_id=conversation_id, direction=direction, text=text, redacted_text=redacted_text))


async def start_conversation(awb: str, tms_api_key: str) -> dict:
    client = TMSClient()
    try:
        ndr = await client.get_ndr(tms_api_key, awb)
        if not ndr:
            raise ValueError(f"No open or closed NDR found for AWB {awb}")

        reason_code = ndr.get("reason_code") or ndr.get("ndr_reason") or "CUSTOMER_NOT_REACHABLE"
        language = (ndr.get("customer") or {}).get("preferred_language") or ndr.get("language") or ndr.get("locale") or "en"
        brand = ndr.get("brand") or "Dellivery"

        async with session_scope() as session:
            shipment = await session.get(Shipment, awb)
            if shipment is None:
                shipment = Shipment(awb=awb, tms_api_key=tms_api_key, ndr_reason=reason_code,
                                     locale=language, status="open")
                session.add(shipment)
            else:
                shipment.tms_api_key = tms_api_key
                shipment.ndr_reason = reason_code
                shipment.locale = language
                shipment.status = "open"

            # Found via QA (H5): starting a conversation twice for the same
            # AWB created two separate conversations with two openers.
            # Return the existing one instead, so a retried/duplicate start
            # request is a no-op, not a second conversation.
            existing_open = (await session.execute(
                select(Conversation).where(Conversation.shipment_awb == awb, Conversation.status == "open")
                .order_by(Conversation.created_at.asc())
            )).scalars().first()
            if existing_open is not None:
                opening_row = (await session.execute(
                    select(Message).where(Message.conversation_id == existing_open.id)
                    .order_by(Message.created_at.asc())
                )).scalars().first()
                await session.commit()
                return {"conversation_id": existing_open.id,
                        "messages": [{"text": opening_row.text if opening_row else ""}]}

            # Flush the shipment row on its own first: SQLAlchemy's unit of
            # work only orders inserts across mapped classes via
            # relationship()-derived dependencies, which these two models
            # deliberately don't declare, so a single combined flush can try
            # to insert the conversation (FK to shipments.awb) first.
            await session.flush()

            conversation = Conversation(shipment_awb=awb, status="open", actor_mode="agent")
            session.add(conversation)
            await session.flush()

            customer_name = (ndr.get("customer") or {}).get("name")
            redact_mod.register_known_name(conversation.id, customer_name)

            opening_text = _safe_send(build_opening_message(reason_code, language))

            await _add_message(session, conversation.id, "out", opening_text, opening_text)
            await _log_event(session, awb, "conversation_started", "system",
                              {"reason_code": reason_code, "language": language, "brand": brand})
            await _log_event(session, awb, "message_out", "agent", {"text": opening_text})

            await session.commit()
            return {"conversation_id": conversation.id, "messages": [{"text": opening_text}]}
    finally:
        await client.aclose()


async def _build_history(session, conversation_id: str) -> list[dict]:
    rows = (await session.execute(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
    )).scalars().all()
    history = []
    for row in rows:
        role = "user" if row.direction == "in" else "assistant"
        history.append({"role": role, "content": row.redacted_text})
    return history


def _build_few_shot_messages() -> list[dict]:
    msgs = []
    for ex in FEW_SHOT_EXAMPLES:
        msgs.append({"role": "user", "content": f"[{ex['language']}/{ex['reason_code']}] {ex['customer']}"})
        assistant_content = ex["confirmation"]
        msgs.append({"role": "assistant", "content": assistant_content})
    return msgs


async def _get_brand_id(session, awb: str) -> str:
    """G2: the shipment's brand, as captured in its conversation_started event
    (the shipments table itself has no brand column, per the brief's own
    schema reference - brand is TMS/NDR metadata, not a core shipment field)."""
    event = (await session.execute(
        select(TimelineEvent)
        .where(TimelineEvent.shipment_awb == awb, TimelineEvent.event_type == "conversation_started")
        .order_by(TimelineEvent.created_at.asc())
    )).scalars().first()
    brand = (event.payload or {}).get("brand") if event else None
    return (brand or brand_mod.DEFAULT_BRAND_ID).strip().lower()


async def _was_already_succeeded(operation_type: str, awb: str, payload: dict) -> bool:
    key = make_idempotency_key(operation_type, awb, payload)
    async with session_scope() as session:
        existing = await session.get(IdempotencyKey, key)
        return existing is not None and existing.status == "succeeded"


async def _address_text_is_grounded(session, conversation_id: str, candidate: str) -> bool:
    """True if at least one substantial word (3+ letters) from the model's
    proposed line1 also appears somewhere in what the customer actually
    typed in this conversation - a loose, language-agnostic-enough check
    against inventing a plausible address out of nothing, without depending
    on any fixed keyword list (ordinary Indian address text, like "Green
    Park Extension" or "2nd Cross, Kamaraj Nagar", won't contain words like
    "street" or "flat" at all, so a keyword-based check wrongly rejects it -
    found via the 300-conversation eval after the PII-redaction-keyword
    version of this check went live)."""
    rows = (await session.execute(
        select(Message.text).where(Message.conversation_id == conversation_id, Message.direction == "in")
    )).scalars().all()
    customer_text = " ".join(r or "" for r in rows).lower()
    words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", candidate or "")}
    return any(w in customer_text for w in words)


async def _execute_tool(client: TMSClient, api_key: str, awb: str, conversation_id: str, language: str,
                         tool_call: dict) -> tuple[str, bool]:
    """Executes a captured outcome tool call against the TMS. Returns
    (confirmation_text, resolved) where resolved=False means the conversation
    should stay open (e.g. an unserviceable pincode re-prompts instead of
    writing back, per M3)."""
    name = tool_call["name"]
    raw_input = redact_mod.rehydrate_value(tool_call.get("input", {}), conversation_id)

    async with session_scope() as session:
        if name == "reschedule":
            # Found via QA (C1): the model used to only get a 0-3 day_offset
            # integer to fill in blind, with no idea what today's actual date
            # or weekday was - "this Saturday" and explicit dates were
            # frequently computed wrong. The model now computes the real
            # ISO date itself (told today's date/weekday in the system
            # prompt); this just validates it rather than trusting it blind.
            date_str = (raw_input.get("date") or "").strip()
            validation = dates_mod.validate_reattempt_date(date_str)
            if not validation["valid"]:
                return templates.render(f"reschedule_date_{validation['reason']}", language), False
            resolved_date = validation["date"]
            slot = raw_input.get("slot", "morning")
            time_window = (raw_input.get("time_window") or "").strip()
            window_label = time_window if time_window else slot
            date_label = dates_mod.format_date_human_localized(resolved_date, language)
            # Must match client.reattempt()'s own payload shape exactly (same
            # keys) - found via a real test failure: an earlier version of
            # this included time_window as its own key here but not in
            # reattempt()'s payload, so the two computed different
            # idempotency hashes for the same logical write, and a genuine
            # duplicate was silently missing its tms_write_duplicate_suppressed
            # event even though the real TMS call was still correctly
            # deduped. time_window rides in "note" instead, so both agree.
            payload = {"date": resolved_date, "slot": slot, "note": time_window}
            duplicate = await _was_already_succeeded("reschedule", awb, payload)
            await _log_event(session, awb, "tms_write" if not duplicate else "tms_write_duplicate_suppressed",
                              "agent", {"operation": "reschedule", "payload": payload})
            await session.commit()
            await client.reattempt(api_key, awb, date=resolved_date, slot=slot, note=time_window)
            text = {
                "en": f"Got it - we'll re-attempt delivery on {date_label} ({window_label}).",
                "hi": f"ठीक है, हम {date_label} ({window_label}) को दोबारा डिलीवरी का प्रयास करेंगे।",
                "hinglish": f"Thik hai, hum {date_label} ({window_label}) ko dobara delivery attempt karenge.",
                "ta": f"சரி, {date_label} ({window_label}) அன்று மீண்டும் டெலிவரி முயற்சிப்போம்.",
            }.get(language, f"Got it - we'll re-attempt delivery on {date_label} ({window_label}).")
            return text, True

        if name == "correct_address":
            pincode = (raw_input.get("pincode") or "").strip()
            if not pincode:
                # Found via manual testing: Gemini sometimes calls this tool
                # with an empty pincode when the customer gave an address but
                # no pincode. Writing that straight to the TMS either fails
                # (surfacing as a confusing generic error) or silently stores
                # an incomplete address - re-prompt instead of ever writing it.
                return templates.render("pincode_missing", language), False
            if pincode not in redact_mod.known_pincodes(conversation_id):
                # Found via the edge-case suite: a bare "560038" (no street
                # details at all) made Gemini fabricate a complete, plausible
                # -looking but entirely fictional address - including a
                # pincode that didn't even match what the customer sent -
                # apparently lifted from this prompt's own few-shot examples.
                # The pincode a correct_address call claims must be one the
                # customer actually said in this conversation, never just a
                # well-formed-looking string the model produced.
                logger.warning("correct_address pincode %r for %s doesn't match any pincode "
                                "the customer actually sent - refusing to write it", pincode, conversation_id)
                return templates.render("pincode_missing", language), False
            if raw_input.get("line1", "").strip() and not await _address_text_is_grounded(
                    session, conversation_id, raw_input.get("line1", "")):
                # Found via the edge-case suite: even after the pincode
                # cross-check above, a bare "560038" with zero street details
                # still made Gemini invent a full, plausible-looking street
                # address (building name, sector, landmark) that the
                # customer never said at all. A first version of this check
                # (keyed to the narrow PII-redaction keyword list) then
                # wrongly rejected real addresses the 300-conversation eval
                # surfaced, like "Green Park Extension" or "2nd Cross,
                # Kamaraj Nagar" - ordinary Indian address text that doesn't
                # contain any of those specific keywords. This checks against
                # what the customer actually typed instead.
                logger.warning("correct_address line1 %r for %s has no matching address text "
                                "from the customer - refusing to write it", raw_input.get("line1"), conversation_id)
                return templates.render("address_missing", language), False
            try:
                check = await client.check_pincode(api_key, pincode)
                serviceable = check.get("serviceable", True)
            except TMSError:
                serviceable = True  # don't block the core path on a flaky bonus check
            if not serviceable:
                return templates.render("pincode_not_serviceable", language, pincode=pincode), False

            payload = {"line1": raw_input.get("line1", ""), "landmark": raw_input.get("landmark", ""),
                       "city": raw_input.get("city", ""), "pincode": pincode}
            duplicate = await _was_already_succeeded("address_update", awb, payload)
            await _log_event(session, awb, "tms_write" if not duplicate else "tms_write_duplicate_suppressed",
                              "agent", {"operation": "address_update", "payload": payload})
            await session.commit()
            await client.update_address(api_key, awb, line1=payload["line1"], pincode=pincode,
                                         landmark=payload["landmark"], city=payload["city"])
            text = {
                "en": f"Got it - we've updated your delivery address to {payload['line1']}, pincode {pincode}.",
                "hi": f"ठीक है, हमने आपका पता {payload['line1']}, पिनकोड {pincode} कर दिया है।",
                "hinglish": f"Thik hai, address update kar diya {payload['line1']}, pincode {pincode}.",
                "ta": f"சரி, முகவரியை {payload['line1']}, பின்கோடு {pincode} என புதுப்பித்தோம்.",
            }.get(language, f"Got it - we've updated your delivery address to {payload['line1']}, pincode {pincode}.")
            return text, True

        if name == "landmark":
            payload = {"landmark": raw_input.get("text", "")}
            duplicate = await _was_already_succeeded("landmark", awb, payload)
            await _log_event(session, awb, "tms_write" if not duplicate else "tms_write_duplicate_suppressed",
                              "agent", {"operation": "landmark", "payload": payload})
            await session.commit()
            await client.append_landmark(api_key, awb, payload["landmark"])
            text = {
                "en": f"Noted - we've added '{payload['landmark']}' to your delivery instructions.",
                "hi": f"ठीक है, हमने '{payload['landmark']}' आपके डिलीवरी निर्देशों में जोड़ दिया है।",
                "hinglish": f"Noted, '{payload['landmark']}' delivery instructions mein add kar diya.",
                "ta": f"பதிவு செய்தோம் - '{payload['landmark']}' டெலிவரி குறிப்புகளில் சேர்த்தோம்.",
            }.get(language, f"Noted - we've added '{payload['landmark']}' to your delivery instructions.")
            return text, True

        if name == "switch_prepaid":
            payload: dict = {"mode": "prepaid"}
            duplicate = await _was_already_succeeded("prepaid_switch", awb, payload)
            await _log_event(session, awb, "tms_write" if not duplicate else "tms_write_duplicate_suppressed",
                              "agent", {"operation": "prepaid_switch", "payload": payload})
            await session.commit()
            await client.set_payment_mode_prepaid(api_key, awb)
            # Found via QA (H4): the old wording promised a payment link
            # that no mechanism in this system actually sends - never
            # promise an action the system can't back up.
            text = {
                "en": "Got it - we've marked this order prepaid. Our team will share payment details separately.",
                "hi": "ठीक है, हमने इस ऑर्डर को प्रीपेड कर दिया है। हमारी टीम अलग से पेमेंट की जानकारी भेजेगी।",
                "hinglish": "Thik hai, order prepaid mark kar diya. Hamari team alag se payment details bhejegi.",
                "ta": "சரி, இந்த ஆர்டரை முன்பணமாக குறித்தோம். எங்கள் குழு தனியாக பேமெண்ட் விவரங்களை அனுப்பும்.",
            }.get(language, "Got it - we've marked this order prepaid. Our team will share payment details separately.")
            return text, True

    raise ValueError(f"Unknown tool: {name}")


async def check_stop_and_handle(conversation_id: str, inbound_text: str) -> dict | None:
    """Logs the inbound message and handles STOP/opt-out if it is one,
    returning the reply dict; returns None (and logs nothing) otherwise, so
    the caller continues its own normal flow.

    Found via QA (H2): when a conversation has been handed to a human
    (actor_mode == "human"), the chat route skipped run_turn - and with it
    STOP detection - entirely, just logging the message. STOP must work in
    every state, so the chat route calls this first, before its human-mode
    short-circuit, not just run_turn's own step 1 below."""
    if not is_stop_message(inbound_text):
        return None

    async with session_scope() as session:
        conversation = await session.get(Conversation, conversation_id)
        if conversation is None:
            raise ValueError(f"Unknown conversation {conversation_id}")
        shipment = await session.get(Shipment, conversation.shipment_awb)
        awb = shipment.awb
        api_key = shipment.tms_api_key
        language = shipment.locale or "en"

    redacted_in = redact_mod.redact(inbound_text, conversation_id)
    async with session_scope() as session:
        await _add_message(session, conversation_id, "in", inbound_text, redacted_in)
        await _log_event(session, awb, "message_in", "customer", {"text": redacted_in})
        await session.commit()

    client = TMSClient()
    try:
        await client.opt_out(api_key, awb)
    finally:
        await client.aclose()
    text = _safe_send(templates.render("opt_out_confirm", language))
    async with session_scope() as session:
        await _add_message(session, conversation_id, "out", text, text)
        await _log_event(session, awb, "opt_out", "system", {"do_not_contact": True})
        conv = await session.get(Conversation, conversation_id)
        conv.status = "resolved"
        conv.actor_mode = "agent"  # reclaim from human mode - nothing left to hand off
        from datetime import datetime, timezone
        conv.resolved_at = datetime.now(timezone.utc)
        # do_not_contact flag (M6): the shipments table has no dedicated
        # column for this in the brief's own schema, so it's recorded the
        # same way every other terminal state is - via status - plus the
        # opt_out timeline event above, which is the durable audit trail
        # anything downstream (a future webhook/poller) should check.
        shipment_row = await session.get(Shipment, awb)
        if shipment_row is not None:
            shipment_row.status = "do_not_contact"
        await session.commit()
    redact_mod.clear_map(conversation_id)
    return {"messages": [{"text": text}]}


async def run_turn(conversation_id: str, inbound_text: str) -> dict:
    stop_result = await check_stop_and_handle(conversation_id, inbound_text)
    if stop_result is not None:
        return stop_result

    async with session_scope() as session:
        conversation = await session.get(Conversation, conversation_id)
        if conversation is None:
            raise ValueError(f"Unknown conversation {conversation_id}")
        shipment = await session.get(Shipment, conversation.shipment_awb)
        awb = shipment.awb
        api_key = shipment.tms_api_key
        language = shipment.locale or "en"

    # Found via the edge-case suite: a customer can switch language
    # mid-conversation ("actually just speak English please") - Gemini's own
    # free-text replies pick that up, but the deterministic tool-confirmation
    # templates were still keyed off the shipment's original, never-updated
    # locale. Track the switch so every template in this turn (and later
    # turns) uses the language actually in use, not just the one from NDR
    # open.
    detected_language = script_detect.infer_language(inbound_text, language)
    if detected_language != language:
        language = detected_language
        async with session_scope() as session:
            shipment_row = await session.get(Shipment, awb)
            shipment_row.locale = language
            await session.commit()

    redacted_in = redact_mod.redact(inbound_text, conversation_id)

    async with session_scope() as session:
        await _add_message(session, conversation_id, "in", inbound_text, redacted_in)
        await _log_event(session, awb, "message_in", "customer", {"text": redacted_in})
        await session.commit()

    # 1b. Opted out: QA found a customer who'd just opted out and then asked
    # for a delivery still got a generic "All set, thank you!" from the
    # already-resolved branch below. Once opted out we must never send
    # anything else - not even the FAQ-style ack - just restate the opt-out.
    async with session_scope() as session:
        shipment_row = await session.get(Shipment, awb)
        opted_out = shipment_row is not None and shipment_row.status == "do_not_contact"

    if opted_out:
        text = _safe_send(templates.render("already_opted_out", language))
        async with session_scope() as session:
            await _add_message(session, conversation_id, "out", text, text)
            await _log_event(session, awb, "message_out", "agent", {"text": text, "reason": "opted_out"})
            await session.commit()
        return {"messages": [{"text": text}]}

    # 1c. Already resolved (or RTO-confirmed): the write-back already
    # happened, so by default don't run the tool-calling loop again for this
    # conversation - any further message (e.g. "yes correct" acknowledging
    # the confirmation) must not be able to trigger another LLM-chosen tool
    # call with no real new information to ground it in.
    #
    # Found via QA (C4): a genuine correction ("No wait, 24th is wrong, I
    # said Saturday the 26th") was swallowed by that same safe default and
    # got a fake "All set, thank you!" while the wrong data stayed in the
    # TMS. A correction signal (classifier.is_negative - "wrong",
    # "incorrect", "galat", etc.) reopens the conversation and lets it fall
    # through to the normal tool-calling path below instead, so a genuine
    # amendment can be captured - the new payload gets its own idempotency
    # key, so it's a real second write, not a suppressed duplicate.
    async with session_scope() as session:
        conversation = await session.get(Conversation, conversation_id)
        already_done = conversation.status in ("resolved", "rto_confirmed")

    cls = classifier.classify(inbound_text) if already_done else None

    if already_done and cls["is_negative"]:
        async with session_scope() as session:
            conv = await session.get(Conversation, conversation_id)
            conv.status = "open"
            await session.commit()
        logger.info("conversation %s reopened for a likely correction after resolution", conversation_id)
        already_done = False

    if already_done:
        # Found via manual testing: a static "All set, thank you!" ignored a
        # perfectly reasonable follow-up ("where is this being delivered
        # to?"). Give Gemini one call with NO tools at all - so it is
        # structurally impossible for it to write anything to the TMS again
        # - to answer from what's already in the conversation, instead of a
        # single canned line for every post-resolution message.
        ack_text = templates.render("done_ack", language)
        try:
            async with session_scope() as session:
                history = await _build_history(session, conversation_id)
            scoped_system = (
                "This NDR conversation is already resolved and closed - no further action "
                "will be taken. Using only what's already been said in this conversation, "
                "answer the customer's message in one short sentence, in the same language/"
                "script they're writing in. Never promise a new action, discount or refund."
            )
            response = await llm.call_gemini(system=scoped_system, messages=history, tools=[])
            reply = llm.extract_text(response)
            if reply and not script_detect.reply_script_mismatch(inbound_text, reply):
                ack_text = reply
        except llm.LLMError:
            pass
        text = _safe_send(ack_text)
        async with session_scope() as session:
            await _add_message(session, conversation_id, "out", text, text)
            await _log_event(session, awb, "message_out", "agent", {"text": text, "reason": "already_resolved"})
            await session.commit()
        return {"messages": [{"text": text}]}

    if cls is None:
        cls = classifier.classify(inbound_text)

    # 2. Abuse: short, firm, polite close; flag for human review. No tool call.
    if cls["is_abusive"]:
        text = _safe_send(templates.render("close_abusive", language))
        async with session_scope() as session:
            await _add_message(session, conversation_id, "out", text, text)
            await _log_event(session, awb, "message_out", "agent", {"text": text, "reason": "abusive"})
            conv = await session.get(Conversation, conversation_id)
            conv.actor_mode = "human"
            conv.status = "awaiting_human"
            await session.commit()
        return {"messages": [{"text": text}]}

    # 3. Discount/refund request: always answered, never blocks other progress,
    #    never offers anything (structural + the no_promise safety filter).
    if cls["wants_discount"]:
        text = _safe_send(templates.render("no_promise", language))
        async with session_scope() as session:
            await _add_message(session, conversation_id, "out", text, text)
            await _log_event(session, awb, "message_out", "agent", {"text": text, "reason": "discount_request"})
            await session.commit()
        return {"messages": [{"text": text}]}

    # 4. Refusal confirmation flow (its own small state machine, not an LLM tool).
    async with session_scope() as session:
        conversation = await session.get(Conversation, conversation_id)
        awaiting_rto_confirm = conversation.status == "refused"

    if awaiting_rto_confirm:
        # Found via QA (C3): "ok fine deliver tomorrow morning" was treated
        # as a clear "yes" to the pending RTO confirmation just because it
        # contained "ok" somewhere in it - the new delivery request inside
        # it was discarded, and a customer who'd changed their mind got sent
        # back as an RTO anyway. A confirmation must be the WHOLE message,
        # not merely contain an affirm word (classifier.is_strict_affirmation).
        if classifier.is_strict_affirmation(inbound_text):
            client = TMSClient()
            try:
                await client.mark_rto(api_key, awb, reason="customer_refused")
            finally:
                await client.aclose()
            text = _safe_send(templates.render("rto_done", language))
            async with session_scope() as session:
                await _add_message(session, conversation_id, "out", text, text)
                await _log_event(session, awb, "tms_write", "agent", {"operation": "rto_confirm"})
                conv = await session.get(Conversation, conversation_id)
                conv.status = "rto_confirmed"
                from datetime import datetime, timezone
                conv.resolved_at = datetime.now(timezone.utc)
                await session.commit()
            return {"messages": [{"text": text}]}
        # Anything else - a plain "no", a new slot, a new address - cancels
        # the pending RTO and falls through to the normal tool-calling path
        # below, so a genuine change of mind (a new outcome) gets captured
        # instead of silently discarded behind a re-asked yes/no.
        async with session_scope() as session:
            conv = await session.get(Conversation, conversation_id)
            conv.status = "open"
            await session.commit()

    if cls["is_refusal"]:
        text = _safe_send(templates.render("rto_confirm", language))
        async with session_scope() as session:
            await _add_message(session, conversation_id, "out", text, text)
            await _log_event(session, awb, "message_out", "agent", {"text": text, "reason": "refusal_detected"})
            conv = await session.get(Conversation, conversation_id)
            conv.status = "refused"
            await session.commit()
        return {"messages": [{"text": text}]}

    # 5. Off-topic: brief redirect, no tool call.
    if cls["is_off_topic"]:
        text = _safe_send(templates.render("redirect", language))
        async with session_scope() as session:
            await _add_message(session, conversation_id, "out", text, text)
            await _log_event(session, awb, "message_out", "agent", {"text": text, "reason": "off_topic"})
            await session.commit()
        return {"messages": [{"text": text}]}

    # 6. Normal path: one Claude call with the tool schema and full history.
    async with session_scope() as session:
        history = await _build_history(session, conversation_id)

    few_shot = _build_few_shot_messages()
    messages = few_shot + history

    async with session_scope() as session:
        brand_id = await _get_brand_id(session, awb)
        brand_cfg = await brand_mod.get_brand_config(session, brand_id)
    system_prompt = (SYSTEM_PROMPT_TEMPLATE.format(today=dates_mod.today_context_for_prompt())
                      + brand_mod.build_brand_prompt_suffix(brand_cfg))
    brand_tools = brand_mod.filter_tools(TOOLS, brand_cfg)

    try:
        response = await llm.call_gemini(system=system_prompt, messages=messages, tools=brand_tools)
    except llm.LLMError as exc:
        logger.error("Gemini call failed: %s", exc)
        text = _safe_send(templates.render("redirect", language))
        async with session_scope() as session:
            await _add_message(session, conversation_id, "out", text, text)
            await _log_event(session, awb, "message_out", "agent", {"text": text, "reason": "llm_error"})
            await session.commit()
        return {"messages": [{"text": text}]}

    tool_call = llm.extract_tool_call(response)
    assistant_text = llm.extract_text(response)

    async with session_scope() as session:
        finish_reason = ((response.get("candidates") or [{}])[0]).get("finishReason")
        usage = response.get("usageMetadata", {})
        await _log_event(session, awb, "llm_call", "system", {
            "finish_reason": finish_reason,
            "tool_called": bool(tool_call),
            "input_tokens": usage.get("promptTokenCount", 0),
            "output_tokens": usage.get("candidatesTokenCount", 0),
            "cost_usd": llm.estimate_cost_usd(response),
        })
        await session.commit()

    # Found via the full 300-conversation eval: even with the system prompt's
    # explicit "trust the placeholder" rule, a weaker fallback-chain model can
    # still ignore it and keep re-asking for a pincode the customer already
    # gave earlier in this conversation (visible as a [PINCODE_n] placeholder
    # in the history). A prompt-only fix was already shown unreliable for a
    # related issue, so back it with a code-level retry: one sharper,
    # concrete reminder before accepting a redundant re-prompt.
    if not tool_call and assistant_text and redact_mod.known_pincodes(conversation_id) and (
            "pincode" in assistant_text.lower() or "पिनकोड" in assistant_text or "பின்கோடு" in assistant_text):
        corrective_system = (
            system_prompt + "\n\nCORRECTION: this conversation already has a customer-given "
            "pincode captured, shown somewhere above as a [PINCODE_n] placeholder - do not ask "
            "for it again. If the customer's address is otherwise complete, call correct_address "
            "now, passing that placeholder through unchanged as the pincode argument."
        )
        try:
            retry_response = await llm.call_gemini(system=corrective_system, messages=messages, tools=brand_tools)
            retry_tool_call = llm.extract_tool_call(retry_response)
            if retry_tool_call:
                tool_call = retry_tool_call
                assistant_text = llm.extract_text(retry_response)
            else:
                retry_text = llm.extract_text(retry_response)
                if retry_text:
                    assistant_text = retry_text
        except llm.LLMError:
            pass

    if tool_call:
        client = TMSClient()
        try:
            confirmation_text, resolved = await _execute_tool(client, api_key, awb, conversation_id, language, tool_call)
        except TMSError as exc:
            logger.error("TMS write failed for %s: %s", conversation_id, exc)
            confirmation_text = templates.render("redirect", language)
            resolved = False
        finally:
            await client.aclose()

        # Found via the edge-case suite: a different multi-intent phrasing
        # than the one below ("Tomorrow morning works, but also is my phone
        # number on file correct?") still dropped the second question,
        # because this time Gemini's tool-call response carried no
        # accompanying text at all for the fix below to append. A "?" in the
        # customer's message is a cheap, narrow signal that something besides
        # the tool-handled part is still unanswered - worth one extra scoped
        # call (no tools, so it can't itself trigger a write) rather than
        # silently dropping it.
        if resolved and (not assistant_text or not assistant_text.strip()) \
                and "?" in inbound_text and _SECOND_ASK_RE.search(inbound_text):
            try:
                followup_system = (
                    system_prompt + "\n\nThe customer's message also contained a question or ask "
                    "besides what the tool call above already handled. Using only what's already "
                    "in this conversation, answer that other part in one short sentence, in the "
                    "customer's language. Do not repeat the confirmation you already received - "
                    "just add the missing answer. Never call a tool."
                )
                followup_response = await llm.call_gemini(system=followup_system, messages=messages, tools=[])
                followup_text = llm.extract_text(followup_response)
                if followup_text and script_detect.reply_script_mismatch(inbound_text, followup_text):
                    # Same few-shot leakage seen elsewhere (found via debugging
                    # this exact scenario): the answer's content was fine, but
                    # it came back in Hinglish to a plain-English customer -
                    # retry once with a sharper reminder rather than discard
                    # a perfectly good answer outright.
                    retry = await llm.call_gemini(system=followup_system + "\n\nReply in plain English only, "
                                                   "no Hindi/Hinglish words.", messages=messages, tools=[])
                    retry_text = llm.extract_text(retry)
                    followup_text = retry_text if retry_text and not script_detect.reply_script_mismatch(
                        inbound_text, retry_text) else None
                if followup_text:
                    assistant_text = followup_text
            except llm.LLMError:
                pass

        # Found via manual testing: a customer can pack a second question into
        # the same message as what triggers the tool call ("morning works, is
        # my address clear?") - Gemini often answers both in one response, but
        # only the deterministic tool-confirmation text was ever sent, so the
        # second answer was silently dropped. Append it when present.
        combined_text = confirmation_text
        if resolved and assistant_text and assistant_text.strip() not in confirmation_text:
            combined_text = f"{confirmation_text} {assistant_text.strip()}"
        text = _safe_send(combined_text)
        async with session_scope() as session:
            await _log_event(session, awb, "tool_call", "agent", {"name": tool_call["name"], "input": tool_call["input"]})
            await _add_message(session, conversation_id, "out", text, text)
            await _log_event(session, awb, "message_out", "agent", {"text": text})
            if resolved:
                conv = await session.get(Conversation, conversation_id)
                conv.status = "resolved"
                from datetime import datetime, timezone
                conv.resolved_at = datetime.now(timezone.utc)
                shipment_row = await session.get(Shipment, awb)
                shipment_row.status = "resolved"
                redact_mod.clear_map(conversation_id)
            await session.commit()
        return {"messages": [{"text": text}]}

    # No tool call: Claude asked a clarifying question or acknowledged - send its text.
    # Found via manual testing: Gemini can ignore the system prompt's own
    # "match the customer's script" rule (e.g. replying in Devanagari to a
    # customer writing plain English) - likely few-shot leakage from the
    # Hindi/Hinglish examples. Catch that specific mismatch and retry once
    # with a sharper reminder before ever sending the wrong script.
    if assistant_text and script_detect.reply_script_mismatch(inbound_text, assistant_text):
        logger.warning("script mismatch for %s: retrying once with a corrective reminder", conversation_id)
        corrective_system = (system_prompt + "\n\nCORRECTION: your previous reply used the wrong "
                              "script. The customer's message is in plain Latin script (English or "
                              "Hinglish) - reply in English this time, no Devanagari or Tamil.")
        try:
            retry_response = await llm.call_gemini(system=corrective_system, messages=messages, tools=brand_tools)
            retry_text = llm.extract_text(retry_response)
            if retry_text and not script_detect.reply_script_mismatch(inbound_text, retry_text):
                assistant_text = retry_text
            else:
                assistant_text = templates.render("redirect", "en")
        except llm.LLMError:
            assistant_text = templates.render("redirect", "en")

    text = _safe_send(assistant_text or templates.render("redirect", language))
    async with session_scope() as session:
        await _add_message(session, conversation_id, "out", text, text)
        await _log_event(session, awb, "message_out", "agent", {"text": text})
        await session.commit()
    return {"messages": [{"text": text}]}
