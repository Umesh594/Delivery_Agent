"""Ops console read/action API (M5): live list + filters, conversation view,
human takeover, and metrics - exactly these four, no extra admin scaffolding.
A small `/demo/*` section is also included purely so the console can be
driven end-to-end from the browser (minting a sandbox key, picking a random
open NDR) without needing curl; it is not one of the four required features.
"""
import statistics
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select

from app.agent.orchestrator import _add_message, _log_event, redact_mod
from app.db.models import Conversation, Shipment, TimelineEvent
from app.db.session import session_scope
from app.tms.client import TMSClient

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/conversations")
async def list_conversations(status: str | None = None, reason: str | None = None,
                              language: str | None = None, q: str | None = None,
                              min_age_seconds: int | None = None, max_age_seconds: int | None = None):
    async with session_scope() as session:
        stmt = select(Conversation, Shipment).join(Shipment, Conversation.shipment_awb == Shipment.awb)
        if status:
            stmt = stmt.where(Conversation.status == status)
        if reason:
            stmt = stmt.where(Shipment.ndr_reason == reason)
        if language:
            stmt = stmt.where(Shipment.locale == language)
        if q:
            stmt = stmt.where(Shipment.awb.ilike(f"%{q}%"))
        now = datetime.now(timezone.utc)
        if min_age_seconds is not None:
            stmt = stmt.where(Conversation.created_at <= now - timedelta(seconds=min_age_seconds))
        if max_age_seconds is not None:
            stmt = stmt.where(Conversation.created_at >= now - timedelta(seconds=max_age_seconds))
        stmt = stmt.order_by(Conversation.created_at.desc())
        rows = (await session.execute(stmt)).all()

        out = []
        for conv, shipment in rows:
            age_seconds = (datetime.now(timezone.utc) - _aware(conv.created_at)).total_seconds()
            out.append({
                "conversation_id": conv.id,
                "awb": shipment.awb,
                "status": conv.status,
                "actor_mode": conv.actor_mode,
                "reason_code": shipment.ndr_reason,
                "language": shipment.locale,
                "created_at": conv.created_at.isoformat(),
                "age_seconds": age_seconds,
            })
        return {"conversations": out}


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@router.get("/conversations/{conversation_id}")
async def conversation_detail(conversation_id: str):
    async with session_scope() as session:
        conv = await session.get(Conversation, conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Unknown conversation")
        shipment = await session.get(Shipment, conv.shipment_awb)

        from app.db.models import Message
        messages = (await session.execute(
            select(Message).where(Message.conversation_id == conversation_id).order_by(Message.created_at)
        )).scalars().all()
        timeline = (await session.execute(
            select(TimelineEvent).where(TimelineEvent.shipment_awb == conv.shipment_awb)
            .order_by(TimelineEvent.created_at)
        )).scalars().all()

        return {
            "conversation": {
                "id": conv.id, "status": conv.status, "actor_mode": conv.actor_mode,
                "created_at": conv.created_at.isoformat(),
                "resolved_at": conv.resolved_at.isoformat() if conv.resolved_at else None,
            },
            "shipment": {"awb": shipment.awb, "reason_code": shipment.ndr_reason, "language": shipment.locale,
                         "status": shipment.status},
            # Found via QA (M7): this returned the raw, unredacted text -
            # the one place PII redaction is supposed to apply (the LLM
            # prompt) was fine, but the ops console itself leaked it back
            # out. There's no role/auth system in this app to gate a
            # "reveal raw" option behind, so redacted is simply the default
            # and only view.
            "messages": [{"direction": m.direction, "text": m.redacted_text, "created_at": m.created_at.isoformat()}
                         for m in messages],
            "timeline": [{"event_type": t.event_type, "actor": t.actor, "payload": t.payload,
                          "created_at": t.created_at.isoformat()} for t in timeline],
        }


@router.post("/conversations/{conversation_id}/takeover")
async def takeover(conversation_id: str):
    async with session_scope() as session:
        conv = await session.get(Conversation, conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Unknown conversation")
        conv.actor_mode = "human"
        conv.status = "awaiting_human" if conv.status == "open" else conv.status
        await _log_event(session, conv.shipment_awb, "human_takeover", "human", {})
        await session.commit()
        return {"status": conv.status, "actor_mode": conv.actor_mode}


@router.post("/conversations/{conversation_id}/release")
async def release(conversation_id: str):
    async with session_scope() as session:
        conv = await session.get(Conversation, conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Unknown conversation")
        conv.actor_mode = "agent"
        if conv.status == "awaiting_human":
            conv.status = "open"
        await _log_event(session, conv.shipment_awb, "human_release", "human", {})
        await session.commit()
        return {"status": conv.status, "actor_mode": conv.actor_mode}


class OpsMessageRequest(BaseModel):
    text: str


@router.post("/conversations/{conversation_id}/ops-message")
async def ops_message(conversation_id: str, req: OpsMessageRequest):
    async with session_scope() as session:
        conv = await session.get(Conversation, conversation_id)
        if conv is None:
            raise HTTPException(status_code=404, detail="Unknown conversation")
        redacted = redact_mod.redact(req.text, conversation_id)
        await _add_message(session, conversation_id, "out", req.text, redacted)
        await _log_event(session, conv.shipment_awb, "message_out", "human", {"text": redacted})
        await session.commit()
        return {"ok": True}


@router.get("/metrics")
async def metrics():
    async with session_scope() as session:
        total = (await session.execute(select(func.count()).select_from(Conversation))).scalar_one()
        if total == 0:
            return {"contacted_pct": 0, "resolved_pct": 0, "rescued_pct": 0, "median_time_to_resolve_seconds": None,
                     "total": 0}

        from app.db.models import Message
        contacted = (await session.execute(
            select(func.count(func.distinct(Message.conversation_id))).where(Message.direction == "in")
        )).scalar_one()

        resolved_statuses = ("resolved", "rto_confirmed")
        resolved = (await session.execute(
            select(func.count()).select_from(Conversation).where(Conversation.status.in_(resolved_statuses))
        )).scalar_one()

        rescued = (await session.execute(
            select(func.count()).select_from(Conversation).where(Conversation.status == "resolved")
        )).scalar_one()

        resolved_rows = (await session.execute(
            select(Conversation.created_at, Conversation.resolved_at)
            .where(Conversation.resolved_at.is_not(None))
        )).all()
        durations = [(_aware(r.resolved_at) - _aware(r.created_at)).total_seconds() for r in resolved_rows]
        median_ttr = statistics.median(durations) if durations else None

        # G1: cost per rescued shipment, from the cost_usd this orchestrator
        # already logs on every llm_call timeline event.
        llm_events = (await session.execute(
            select(TimelineEvent.payload).where(TimelineEvent.event_type == "llm_call")
        )).scalars().all()
        total_cost_usd = sum((p or {}).get("cost_usd", 0) for p in llm_events)
        cost_per_rescued_usd = round(total_cost_usd / rescued, 5) if rescued else None

        return {
            "contacted_pct": round(100 * contacted / total, 1),
            "resolved_pct": round(100 * resolved / total, 1),
            "rescued_pct": round(100 * rescued / total, 1),
            "median_time_to_resolve_seconds": median_ttr,
            "cost_per_rescued_usd": cost_per_rescued_usd,
            "total": total,
        }


# --- Demo-only helpers (not one of the four M5 features) ---

class DemoTenantRequest(BaseModel):
    name: str = "dellivery-demo"


@router.post("/demo/sandbox-key")
async def demo_sandbox_key(req: DemoTenantRequest):
    client = TMSClient()
    try:
        result = await client.create_tenant(req.name)
    finally:
        await client.aclose()
    return result


@router.get("/demo/random-ndr")
async def demo_random_ndr(tms_api_key: str):
    import random
    client = TMSClient()
    try:
        items = await client.list_ndr_page(tms_api_key, status="open", page=1, per_page=50)
        data = items.get("data", [])
        if not data:
            raise HTTPException(status_code=404, detail="No open NDRs available")
        return random.choice(data)
    finally:
        await client.aclose()
