"""The two mandatory test hooks (kept exactly as specified), gated entirely
behind EVAL_HOOKS_ENABLED."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app.agent.orchestrator import check_stop_and_handle, run_turn, start_conversation
from app.config import get_settings
from app.db.models import Conversation
from app.db.session import session_scope
from app.tms.client import TMSError

router = APIRouter(prefix="/api/eval", tags=["eval"])


class StartConversationRequest(BaseModel):
    awb: str
    tms_api_key: str


class SendMessageRequest(BaseModel):
    text: str


def _require_eval_enabled() -> None:
    if not get_settings().EVAL_HOOKS_ENABLED:
        raise HTTPException(status_code=404, detail="Not Found")


@router.post("/conversations")
async def eval_start_conversation(req: StartConversationRequest):
    _require_eval_enabled()
    try:
        result = await start_conversation(req.awb, req.tms_api_key)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except TMSError as exc:
        # Found via QA (H7): an invalid TMS key fell straight through as an
        # unhandled exception - an empty 500 with no explanation.
        status = exc.status if exc.status in (401, 403) else 502
        raise HTTPException(status_code=status, detail=str(exc))
    return result


@router.post("/conversations/{conversation_id}/messages")
async def eval_send_message(conversation_id: str, req: SendMessageRequest):
    _require_eval_enabled()
    async with session_scope() as session:
        conversation = await session.get(Conversation, conversation_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="Unknown conversation")
        is_human = conversation.actor_mode == "human"

    # Found via QA (H2): STOP after a human hand-off must still work, which
    # this route's is_human short-circuit below would otherwise bypass.
    stop_result = await check_stop_and_handle(conversation_id, req.text)
    if stop_result is not None:
        return stop_result

    if is_human:
        # A human-mode conversation has no agent reply to generate for this
        # turn, but the customer's message must still never be silently
        # dropped (per the brief), and any reply the ops agent already sent
        # through the takeover UI since the customer's previous turn ("queued"
        # from the eval caller's point of view, since it polls one request at
        # a time) must still be surfaced here rather than lost.
        from app.agent.orchestrator import _add_message, _log_event, redact_mod
        from app.db.models import Message

        async with session_scope() as session:
            # Anchor on the customer's previous inbound message, if any - any
            # "out" message after that point is new since the last time this
            # endpoint answered. On the customer's very first reply there is
            # no prior inbound message yet, so anchor on the opening message
            # instead (it was already returned by /api/eval/conversations and
            # must not be re-returned here).
            prior_in = (await session.execute(
                select(Message).where(Message.conversation_id == conversation_id, Message.direction == "in")
                .order_by(Message.created_at.desc())
            )).scalars().first()
            if prior_in is not None:
                cutoff = prior_in.created_at
            else:
                opening = (await session.execute(
                    select(Message).where(Message.conversation_id == conversation_id)
                    .order_by(Message.created_at.asc())
                )).scalars().first()
                cutoff = opening.created_at if opening else None

            redacted = redact_mod.redact(req.text, conversation_id)
            await _add_message(session, conversation_id, "in", req.text, redacted)
            await _log_event(session, conversation.shipment_awb, "message_in", "customer", {"text": redacted})

            queued_stmt = select(Message).where(Message.conversation_id == conversation_id,
                                                 Message.direction == "out")
            if cutoff is not None:
                queued_stmt = queued_stmt.where(Message.created_at > cutoff)
            queued_stmt = queued_stmt.order_by(Message.created_at.asc())
            queued = (await session.execute(queued_stmt)).scalars().all()

            await session.commit()
        return {"messages": [{"text": m.text} for m in queued]}

    try:
        result = await run_turn(conversation_id, req.text)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return result
