"""Customer-facing chat channel (the WhatsApp-style web chat the brief asks
for), mirroring the eval hooks' semantics but not gated behind
EVAL_HOOKS_ENABLED - this is the actual customer channel, always on.
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.agent.orchestrator import check_stop_and_handle, run_turn, start_conversation
from app.db.models import Conversation, Message
from app.db.session import session_scope
from app.tms.client import TMSError
from sqlalchemy import select

router = APIRouter(prefix="/api/chat", tags=["chat"])


class StartChatRequest(BaseModel):
    awb: str
    tms_api_key: str


class SendChatMessageRequest(BaseModel):
    text: str


@router.post("/start")
async def chat_start(req: StartChatRequest):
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


@router.post("/{conversation_id}/messages")
async def chat_send(conversation_id: str, req: SendChatMessageRequest):
    async with session_scope() as session:
        conversation = await session.get(Conversation, conversation_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="Unknown conversation")
        is_human = conversation.actor_mode == "human"

    # Found via QA (H2): STOP sent after a human hand-off was never honoured
    # at all, because this route used to skip straight to the is_human
    # short-circuit below without ever checking for STOP. It must work in
    # every state, so it's checked here first, regardless of actor_mode.
    stop_result = await check_stop_and_handle(conversation_id, req.text)
    if stop_result is not None:
        return stop_result

    if is_human:
        from app.agent.orchestrator import _add_message, _log_event, redact_mod
        async with session_scope() as session:
            redacted = redact_mod.redact(req.text, conversation_id)
            await _add_message(session, conversation_id, "in", req.text, redacted)
            await _log_event(session, conversation.shipment_awb, "message_in", "customer", {"text": redacted})
            await session.commit()
        return {"messages": []}

    try:
        result = await run_turn(conversation_id, req.text)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return result


@router.get("/{conversation_id}/messages")
async def chat_poll(conversation_id: str):
    async with session_scope() as session:
        conversation = await session.get(Conversation, conversation_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="Unknown conversation")
        rows = (await session.execute(
            select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
        )).scalars().all()
        return {
            "status": conversation.status,
            "actor_mode": conversation.actor_mode,
            "messages": [{"direction": m.direction, "text": m.text, "created_at": m.created_at.isoformat()} for m in rows],
        }
