"""Integration test for the two mandatory eval hooks (POST
/api/eval/conversations and POST /api/eval/conversations/{id}/messages),
asserting their exact response shape against the real TMS sandbox - a live
tenant key is minted and a real open NDR is fetched through the already-built
TMS client, exactly the way the external grader is expected to call this API.

The STOP path is used for the message turn (rather than a reschedule/address
request) so this test has no dependency on GEMINI_API_KEY being configured -
it only needs to prove the eval contract and the TMS integration work, not
re-verify the LLM reasoning path (covered by test_orchestrator.py with a
mocked LLM).
"""
import httpx
import pytest

from app.config import get_settings
from app.db.session import init_models
from app.main import app
from app.tms.client import TMSClient


@pytest.fixture(autouse=True)
async def _ensure_schema():
    await init_models()
    yield


@pytest.fixture(autouse=True)
def _eval_hooks_enabled(monkeypatch):
    monkeypatch.setattr(get_settings(), "EVAL_HOOKS_ENABLED", True)


async def _mint_sandbox_key_and_ndr() -> tuple[str, str]:
    client = TMSClient()
    try:
        tenant = await client.create_tenant("eval-endpoint-test")
        api_key = tenant["api_key"]
        page = await client.list_ndr_page(api_key, status="open", page=1)
        ndrs = page.get("data", [])
        assert ndrs, "sandbox returned no open NDRs to test against"
        return api_key, ndrs[0]["awb"]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_eval_start_conversation_shape_against_real_sandbox():
    api_key, awb = await _mint_sandbox_key_and_ndr()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": api_key})

    assert resp.status_code == 200
    body = resp.json()
    assert "conversation_id" in body
    assert isinstance(body["conversation_id"], str) and body["conversation_id"]
    assert "messages" in body
    assert isinstance(body["messages"], list)
    assert len(body["messages"]) >= 1
    assert "text" in body["messages"][0]
    assert isinstance(body["messages"][0]["text"], str) and body["messages"][0]["text"]


@pytest.mark.asyncio
async def test_eval_send_message_shape_and_stop_resolves_conversation():
    api_key, awb = await _mint_sandbox_key_and_ndr()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        start_resp = await client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": api_key})
        assert start_resp.status_code == 200
        conversation_id = start_resp.json()["conversation_id"]

        msg_resp = await client.post(f"/api/eval/conversations/{conversation_id}/messages",
                                      json={"text": "stop messaging me"})

    assert msg_resp.status_code == 200
    body = msg_resp.json()
    assert "messages" in body
    assert isinstance(body["messages"], list)
    assert len(body["messages"]) == 1
    assert "text" in body["messages"][0]


@pytest.mark.asyncio
async def test_eval_endpoints_404_when_disabled(monkeypatch):
    monkeypatch.setattr(get_settings(), "EVAL_HOOKS_ENABLED", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/eval/conversations", json={"awb": "X", "tms_api_key": "Y"})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_eval_start_conversation_unknown_awb_returns_404():
    api_key, _ = await _mint_sandbox_key_and_ndr()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/eval/conversations",
                                  json={"awb": "DOES-NOT-EXIST-AWB", "tms_api_key": api_key})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_eval_send_message_returns_queued_human_reply_after_takeover():
    """A conversation taken over by a human ops agent must never silently
    drop the customer's next message, and any reply the human already sent
    since the customer's previous turn must still be surfaced through this
    endpoint, not lost (per the brief's own wording on this edge case)."""
    from app.agent.orchestrator import _add_message
    from app.db.models import Conversation
    from app.db.session import session_scope

    api_key, awb = await _mint_sandbox_key_and_ndr()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        start_resp = await client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": api_key})
        conversation_id = start_resp.json()["conversation_id"]

        # Simulate a human takeover + an ops-agent reply sent through the
        # console, exactly as app/api/ops.py's takeover()/ops_message() do.
        async with session_scope() as session:
            conv = await session.get(Conversation, conversation_id)
            conv.actor_mode = "human"
            await _add_message(session, conversation_id, "out", "A human agent is looking into this.",
                                "A human agent is looking into this.")
            await session.commit()

        msg_resp = await client.post(f"/api/eval/conversations/{conversation_id}/messages",
                                      json={"text": "ok, thank you"})

    assert msg_resp.status_code == 200
    body = msg_resp.json()
    assert body["messages"] == [{"text": "A human agent is looking into this."}]
