"""Background reminder/escalation scanner (M3): exactly one reminder after a
configurable silence window, then hand off to a human - independent of the
synchronous eval hooks, so it also covers real webhook/poller-started
conversations. Derives "no reply yet" / "reminder already sent" from the
messages and timeline_events tables rather than extra columns, since the
schema (per the brief's own table reference) keeps conversations minimal.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.agent.orchestrator import _add_message, _log_event, _safe_send
from app.agent import templates
from app.config import get_settings
from app.db.models import Conversation, Message, Shipment, TimelineEvent
from app.db.session import session_scope

logger = logging.getLogger("dellivery.reminder")

_task: asyncio.Task | None = None


async def scan_once() -> None:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(seconds=settings.REMINDER_DELAY_SECONDS)
    escalate_cutoff = now - timedelta(seconds=settings.REMINDER_DELAY_SECONDS * 2)

    async with session_scope() as session:
        open_convos = (await session.execute(
            select(Conversation).where(Conversation.status == "open")
        )).scalars().all()

        for conv in open_convos:
            created_at = conv.created_at
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if created_at > cutoff:
                continue

            has_inbound = (await session.execute(
                select(func.count()).select_from(Message)
                .where(Message.conversation_id == conv.id, Message.direction == "in")
            )).scalar_one()
            if has_inbound:
                continue

            reminder_sent = (await session.execute(
                select(TimelineEvent)
                .where(TimelineEvent.shipment_awb == conv.shipment_awb, TimelineEvent.event_type == "reminder_sent")
                .order_by(TimelineEvent.created_at.desc())
            )).scalars().first()

            if reminder_sent is None:
                shipment = await session.get(Shipment, conv.shipment_awb)
                language = shipment.locale if shipment else "en"
                text = _safe_send(templates.render("reminder", language, brand="Dellivery"))
                await _add_message(session, conv.id, "out", text, text)
                await _log_event(session, conv.shipment_awb, "reminder_sent", "system", {})
                logger.info("reminder sent for conversation %s", conv.id)
                continue

            sent_at = reminder_sent.created_at
            if sent_at.tzinfo is None:
                sent_at = sent_at.replace(tzinfo=timezone.utc)
            if sent_at <= escalate_cutoff:
                conv.status = "awaiting_human"
                conv.actor_mode = "human"
                await _log_event(session, conv.shipment_awb, "escalated", "system",
                                  {"reason": "no reply after reminder"})
                logger.info("escalated conversation %s to ops after no reply", conv.id)

        await session.commit()


async def _loop() -> None:
    settings = get_settings()
    while True:
        try:
            await scan_once()
        except Exception:
            logger.exception("reminder scan failed")
        await asyncio.sleep(settings.REMINDER_SCAN_INTERVAL_SECONDS)


def start_reminder_loop() -> None:
    global _task
    loop = asyncio.get_event_loop()
    _task = loop.create_task(_loop())
