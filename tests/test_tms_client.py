import json

import httpx
import pytest

from app.tms.client import TMSClient, make_idempotency_key
from app.db.session import init_models, session_scope
from app.db.models import IdempotencyKey


@pytest.fixture(autouse=True)
async def _ensure_schema():
    await init_models()
    yield


async def _clear_key(operation_type: str, awb: str, payload: dict) -> None:
    key = make_idempotency_key(operation_type, awb, payload)
    async with session_scope() as session:
        existing = await session.get(IdempotencyKey, key)
        if existing:
            await session.delete(existing)
            await session.commit()


@pytest.mark.asyncio
async def test_pagination_follows_three_pages():
    pages = {
        1: {"data": [{"awb": "A1"}, {"awb": "A2"}], "next_page": 2},
        2: {"data": [{"awb": "A3"}], "next_page": 3},
        3: {"data": [{"awb": "A4"}], "next_page": None},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(dict(request.url.params).get("page", 1))
        return httpx.Response(200, json=pages[page])

    client = TMSClient(base_url="https://fake-tms.test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    result = await client.list_all_ndr("test-key")
    assert [r["awb"] for r in result] == ["A1", "A2", "A3", "A4"]
    await client.aclose()


@pytest.mark.asyncio
async def test_429_backs_off_and_then_succeeds():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.1"})
        return httpx.Response(200, json={"data": [], "next_page": None})

    client = TMSClient(base_url="https://fake-tms.test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    result = await client.list_ndr_page("test-key")
    assert calls["n"] == 2
    assert result == {"data": [], "next_page": None}
    await client.aclose()


@pytest.mark.asyncio
async def test_dropped_write_response_reconciles_instead_of_double_applying():
    """Simulates the TMS 'sometimes loses the response to a write that succeeded':
    the first write call times out from the client's perspective but is actually
    applied server-side. The client must not blindly resend the write; it should
    reconcile via a read first."""
    awb = "AWB-RECONCILE-TEST"
    state = {"applied": False}
    attempts = {"write": 0}

    await _clear_key("reschedule", awb, {"date": "2026-12-25", "slot": "10-14", "note": ""})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/reattempt") and request.method == "POST":
            attempts["write"] += 1
            state["applied"] = True
            if attempts["write"] == 1:
                # Simulate the sandbox losing the response: raise a network-level
                # error the client sees as ambiguous, even though state flipped above.
                raise httpx.ReadTimeout("simulated lost response", request=request)
            return httpx.Response(200, json={"status": "reattempt_scheduled"})
        if request.url.path.startswith("/v1/ndr"):
            if state["applied"]:
                return httpx.Response(200, json={"data": [{"awb": awb, "status": "reattempt_scheduled"}], "next_page": None})
            return httpx.Response(200, json={"data": [{"awb": awb, "status": "open"}], "next_page": None})
        return httpx.Response(404)

    client = TMSClient(base_url="https://fake-tms.test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    result = await client.reattempt("test-key", awb, date="2026-12-25", slot="10-14")

    assert result["status"] == "reattempt_scheduled"
    # Exactly one real write attempt reached the server, despite the ambiguous
    # client-side failure on the first try.
    assert attempts["write"] == 1
    await client.aclose()


@pytest.mark.asyncio
async def test_idempotent_replay_skips_second_tms_call():
    awb = "AWB-IDEMPOTENT-TEST"
    calls = {"n": 0}

    await _clear_key("prepaid_switch", awb, {"mode": "prepaid"})

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"status": "payment_mode_updated"})

    client = TMSClient(base_url="https://fake-tms.test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    r1 = await client.set_payment_mode_prepaid("test-key", awb)
    r2 = await client.set_payment_mode_prepaid("test-key", awb)

    assert calls["n"] == 1  # second call was served from the idempotency store
    assert r1 == r2
    await client.aclose()
