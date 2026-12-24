"""Eval harness (M3/G1): replays the pilot pack's 300 sample conversations
through the real orchestrator - real Gemini calls, with only the TMS HTTP
layer stubbed (these synthetic conversations aren't tied to real sandbox
AWBs, so there is nothing genuine to call) - and compares the observed
outcome to each sample's `gold` action.

The 21 samples with no customer reply (`gold.action == "no_reply"`) can't be
exercised by turn replay at all; those are verified separately, by directly
driving the reminder/escalation scanner against a conversation whose
`created_at` has been backdated past the reminder/escalation windows, which
is the only way to exercise that time-based path without waiting for real
wall-clock time to pass.

Ground truth: the full 300-sample pilot pack carries its own hand-labeled
`gold` field per conversation, which is what this harness actually scores
against (it is strictly more complete than any hand-picked subset).
`data/expected_outcomes.json` is a curated, human-readable subset (100 of
the 300, balanced across every reason_code/language pair) of that same gold
data, kept as the Workflow's requested standalone deliverable and useful for
a quick manual spot-check without parsing the full JSONL pilot pack.

Usage:
    python scripts/eval_harness.py [--limit N]

Writes a full per-conversation report to docs/eval-report.json and prints a
summary (overall accuracy, per-reason-code and per-language breakdown, and
total/average Gemini cost from the cost_usd this orchestrator already logs
on every llm_call timeline event).
"""
import argparse
import asyncio
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.agent import reminder  # noqa: E402
from app.agent.orchestrator import run_turn, start_conversation  # noqa: E402
from app.db.models import Conversation, Shipment, TimelineEvent  # noqa: E402
from app.db.session import init_models, session_scope  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.tms.client import TMSClient  # noqa: E402

SAMPLE_PATH = ROOT / "_pilot_pack_raw" / "extracted" / "sample_conversations.jsonl"
REPORT_PATH = ROOT / "docs" / "eval-report.json"

TOOL_TO_ACTION = {
    "reschedule": "reattempt",
    "correct_address": "address_update",
    "switch_prepaid": "prepaid",
    "landmark": "landmark",
}
REASON_TO_ACTION = {
    "abusive": "close_politely",
    "discount_request": "no_promise",
    "off_topic": "redirect",
}


def load_samples(limit: int | None) -> list[dict]:
    rows = [json.loads(line) for line in SAMPLE_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows[:limit] if limit else rows


def _install_tms_stub() -> dict:
    """Stubs the TMS HTTP layer for the duration of the harness run. Returns
    the original bound methods so they can be restored."""
    originals = {
        "get_ndr": TMSClient.get_ndr,
        "_request": TMSClient._request,
    }

    current_row: dict = {}

    async def fake_get_ndr(self, api_key, awb):
        row = current_row["row"]
        return {
            "reason_code": row["reason_code"],
            "brand": row.get("brand", "Dellivery"),
            "customer": {"preferred_language": row["language"]},
        }

    async def fake_request(self, api_key, method, path, *, json_body=None, headers=None, is_write=False):
        return {"ok": True, "serviceable": True}

    TMSClient.get_ndr = fake_get_ndr
    TMSClient._request = fake_request
    return {"originals": originals, "current_row": current_row}


def _restore_tms(stub_state: dict) -> None:
    TMSClient.get_ndr = stub_state["originals"]["get_ndr"]
    TMSClient._request = stub_state["originals"]["_request"]


async def detect_observed_action(shipment_awb: str) -> str:
    async with session_scope() as session:
        conv = (await session.execute(
            select(Conversation).where(Conversation.shipment_awb == shipment_awb)
        )).scalars().first()
        events = (await session.execute(
            select(TimelineEvent).where(TimelineEvent.shipment_awb == shipment_awb)
            .order_by(TimelineEvent.created_at)
        )).scalars().all()

    if any(e.event_type == "opt_out" for e in events):
        return "opt_out"
    if conv and conv.status == "rto_confirmed":
        return "rto"
    tool_calls = [e for e in events if e.event_type == "tool_call"]
    if tool_calls:
        name = (tool_calls[-1].payload or {}).get("name")
        return TOOL_TO_ACTION.get(name, name or "unknown")
    message_outs = [e for e in events if e.event_type == "message_out"]
    for e in reversed(message_outs):
        reason = (e.payload or {}).get("reason")
        if reason in REASON_TO_ACTION:
            return REASON_TO_ACTION[reason]
    return "unknown"


async def replay_one(row: dict, stub_state: dict, delay: float) -> dict:
    awb = f"EVAL-{row['conversation_id']}-{uuid.uuid4().hex[:6]}"
    stub_state["current_row"]["row"] = row

    try:
        await start_conversation(awb, "eval-harness-fake-key")
    except Exception as exc:  # noqa: BLE001 - we want to record any failure, not crash the whole run
        return {"conversation_id": row["conversation_id"], "gold": row["gold"]["action"],
                 "observed": "error", "match": False, "error": str(exc)}

    async with session_scope() as session:
        conv = (await session.execute(
            select(Conversation).where(Conversation.shipment_awb == awb)
        )).scalars().first()
        conversation_id = conv.id

    error = None
    for i, turn_text in enumerate(row["customer_turns"]):
        if i > 0 and delay:
            # Pace between turns too, not just between conversations: a
            # multi-turn sample fires one Gemini call per turn back-to-back,
            # which blows straight through a free-tier per-minute quota
            # regardless of how long we wait between separate conversations.
            await asyncio.sleep(delay)
        try:
            await run_turn(conversation_id, turn_text)
        except Exception as exc:  # noqa: BLE001
            error = str(exc)
            break

    observed = "error" if error else await detect_observed_action(awb)
    gold = row["gold"]["action"]
    return {"conversation_id": row["conversation_id"], "gold": gold, "observed": observed,
            "match": observed == gold, "error": error}


async def replay_no_reply(row: dict, stub_state: dict) -> dict:
    """Verifies the reminder -> escalation path for a conversation with no
    customer reply, by backdating created_at past both windows instead of
    waiting on real wall-clock time."""
    settings = get_settings()
    awb = f"EVAL-{row['conversation_id']}-{uuid.uuid4().hex[:6]}"
    stub_state["current_row"]["row"] = row
    await start_conversation(awb, "eval-harness-fake-key")

    past = datetime.now(timezone.utc) - timedelta(seconds=settings.REMINDER_DELAY_SECONDS + 60)
    async with session_scope() as session:
        conv = (await session.execute(select(Conversation).where(Conversation.shipment_awb == awb))).scalars().first()
        conv.created_at = past
        await session.commit()

    await reminder.scan_once()

    async with session_scope() as session:
        reminder_sent = (await session.execute(
            select(TimelineEvent).where(TimelineEvent.shipment_awb == awb, TimelineEvent.event_type == "reminder_sent")
        )).scalars().first()

    if reminder_sent is None:
        return {"conversation_id": row["conversation_id"], "gold": "no_reply", "observed": "no_reminder_sent", "match": False}

    further_past = datetime.now(timezone.utc) - timedelta(seconds=settings.REMINDER_DELAY_SECONDS * 2 + 60)
    async with session_scope() as session:
        event = await session.get(TimelineEvent, reminder_sent.id)
        event.created_at = further_past
        await session.commit()

    await reminder.scan_once()

    async with session_scope() as session:
        conv = (await session.execute(select(Conversation).where(Conversation.shipment_awb == awb))).scalars().first()

    escalated = conv.status == "awaiting_human" and conv.actor_mode == "human"
    observed = "no_reply" if escalated else "reminder_only_no_escalation"
    return {"conversation_id": row["conversation_id"], "gold": "no_reply", "observed": observed, "match": escalated}


async def main(limit: int | None, delay: float) -> None:
    await init_models()
    samples = load_samples(limit)
    stub_state = _install_tms_stub()

    results = []
    try:
        for i, row in enumerate(samples, 1):
            if row["gold"]["action"] == "no_reply":
                result = await replay_no_reply(row, stub_state)
            else:
                result = await replay_one(row, stub_state, delay)
                if delay:
                    # The free-tier Gemini quota is tight enough (a handful of
                    # requests/minute) that replaying hundreds of
                    # conversations back-to-back causes a cascade of 429s
                    # that the per-call retry/backoff then has to absorb one
                    # by one. A small fixed pacing delay here is cheaper and
                    # more predictable than relying on reactive retries alone.
                    await asyncio.sleep(delay)
            result["reason_code"] = row["reason_code"]
            result["language"] = row["language"]
            results.append(result)
            print(f"[{i}/{len(samples)}] {row['conversation_id']}: gold={result['gold']} observed={result['observed']} "
                  f"{'OK' if result['match'] else 'MISMATCH'}")
    finally:
        _restore_tms(stub_state)

    # --- cost accounting from the orchestrator's own llm_call timeline events ---
    async with session_scope() as session:
        rows = (await session.execute(
            select(TimelineEvent.payload).where(
                TimelineEvent.event_type == "llm_call",
                TimelineEvent.shipment_awb.like("EVAL-%"),
            )
        )).scalars().all()
    total_cost_usd = sum((p or {}).get("cost_usd", 0) for p in rows)
    total_calls = len(rows)

    total = len(results)
    matches = sum(1 for r in results if r["match"])
    accuracy = round(100 * matches / total, 1) if total else 0.0

    by_reason: dict[str, list[dict]] = {}
    by_language: dict[str, list[dict]] = {}
    for r in results:
        by_reason.setdefault(r["reason_code"], []).append(r)
        by_language.setdefault(r["language"], []).append(r)

    def _bucket_accuracy(bucket: dict[str, list[dict]]) -> dict[str, float]:
        return {k: round(100 * sum(1 for r in v if r["match"]) / len(v), 1) for k, v in bucket.items()}

    summary = {
        "total": total,
        "matches": matches,
        "accuracy_pct": accuracy,
        "accuracy_by_reason_code": _bucket_accuracy(by_reason),
        "accuracy_by_language": _bucket_accuracy(by_language),
        "total_gemini_calls": total_calls,
        "total_cost_usd": round(total_cost_usd, 5),
        "avg_cost_per_conversation_usd": round(total_cost_usd / total, 5) if total else 0.0,
        "mismatches": [r for r in results if not r["match"]],
    }

    REPORT_PATH.write_text(json.dumps({"summary": summary, "results": results}, indent=2), encoding="utf-8")

    print("\n=== Eval summary ===")
    print(f"Accuracy: {matches}/{total} ({accuracy}%)")
    print(f"By reason code: {summary['accuracy_by_reason_code']}")
    print(f"By language: {summary['accuracy_by_language']}")
    print(f"Gemini calls: {total_calls}, total cost: ${summary['total_cost_usd']}, "
          f"avg/conversation: ${summary['avg_cost_per_conversation_usd']}")
    print(f"Full report written to {REPORT_PATH}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="Only replay the first N samples")
    parser.add_argument("--delay", type=float, default=13.0,
                         help="Seconds to pace between Gemini-calling turns, to stay under a 5 req/min free-tier quota")
    args = parser.parse_args()
    asyncio.run(main(args.limit, args.delay))
