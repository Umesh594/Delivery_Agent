import hashlib
import json
import logging
import random

import httpx

from app.config import get_settings
from app.db.models import IdempotencyKey
from app.db.session import session_scope
from app.tms.rate_limiter import KeyedTokenBucketLimiter

logger = logging.getLogger("dellivery.tms")

BASE_DELAY_S = 0.5
CAP_DELAY_S = 8.0
MAX_ATTEMPTS = 4


def _jitter(delay: float) -> float:
    return delay / 2 + random.random() * delay / 2


class TMSError(Exception):
    def __init__(self, message: str, status: int | None = None, body=None):
        super().__init__(message)
        self.status = status
        self.body = body


def make_idempotency_key(operation_type: str, shipment_awb: str, payload: dict) -> str:
    payload_hash = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]
    return f"{operation_type}:{shipment_awb}:{payload_hash}"


class TMSClient:
    """The ONLY code in the project allowed to call the TMS sandbox.

    Enforces: retries with exponential backoff + jitter, a 429 Retry-After
    override, a shared token-bucket rate limiter per API key, transparent
    pagination, and idempotent write-backs guarded by the idempotency_keys
    table plus a reconciliation read on ambiguous (timeout/5xx) write failures.
    """

    def __init__(self, base_url: str | None = None, http_client: httpx.AsyncClient | None = None,
                 rate_limiter: KeyedTokenBucketLimiter | None = None):
        settings = get_settings()
        self.base_url = (base_url or settings.TMS_SANDBOX_BASE_URL).rstrip("/")
        self._client = http_client or httpx.AsyncClient(timeout=15.0)
        self._owns_client = http_client is None
        self.limiter = rate_limiter or KeyedTokenBucketLimiter(settings.TMS_RATE_LIMIT_PER_MINUTE)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request(self, api_key: str | None, method: str, path: str, *, json_body: dict | None = None,
                        headers: dict | None = None, is_write: bool = False) -> dict:
        if api_key:
            await self.limiter.acquire(api_key)

        url = f"{self.base_url}{path}"
        req_headers = {"Content-Type": "application/json"}
        if api_key:
            req_headers["Authorization"] = f"Bearer {api_key}"
        if headers:
            req_headers.update(headers)

        # A timeout/5xx on a WRITE is ambiguous (the TMS may have applied it
        # anyway) and must be resolved by write_back's reconciliation-read,
        # never by blindly resending the mutation — so those raise immediately,
        # on the first occurrence, with no internal retry. A 429 is unambiguous
        # even for a write (the sandbox rejected it before processing, so
        # nothing could have landed) and always gets the full backoff budget.
        # Reads retry in full on every condition, since a read has no side
        # effect to double-apply.
        attempt = 0
        while attempt < MAX_ATTEMPTS:
            attempt += 1
            try:
                resp = await self._client.request(method, url, json=json_body, headers=req_headers)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if is_write:
                    raise TMSError(f"TMS {method} {path} ambiguous failure: {exc}", status=None) from exc
                if attempt >= MAX_ATTEMPTS:
                    raise TMSError(f"TMS {method} {path} failed after {MAX_ATTEMPTS} attempts", status=None) from exc
                delay = _jitter(min(BASE_DELAY_S * (2 ** (attempt - 1)), CAP_DELAY_S))
                logger.warning("TMS %s %s network error, retrying: %s", method, path, exc)
                await self._sleep(delay)
                continue

            if resp.status_code == 429:
                if attempt >= MAX_ATTEMPTS:
                    raise TMSError(f"TMS {method} {path} -> 429 after retries", status=429)
                retry_after = resp.headers.get("Retry-After")
                delay = float(retry_after) if retry_after else _jitter(min(BASE_DELAY_S * (2 ** (attempt - 1)), CAP_DELAY_S))
                logger.warning("TMS %s %s -> 429, backing off %.2fs", method, path, delay)
                await self._sleep(delay)
                continue

            if resp.status_code >= 500:
                if is_write:
                    raise TMSError(f"TMS {method} {path} ambiguous failure: {resp.status_code}", status=resp.status_code)
                if attempt >= MAX_ATTEMPTS:
                    raise TMSError(f"TMS {method} {path} failed after {MAX_ATTEMPTS} attempts", status=resp.status_code)
                delay = _jitter(min(BASE_DELAY_S * (2 ** (attempt - 1)), CAP_DELAY_S))
                logger.warning("TMS %s %s -> %s, retrying", method, path, resp.status_code)
                await self._sleep(delay)
                continue

            try:
                data = resp.json() if resp.content else {}
            except ValueError:
                data = {"raw": resp.text}

            if resp.status_code >= 400:
                raise TMSError(f"TMS {method} {path} -> {resp.status_code}", status=resp.status_code, body=data)

            return data

        raise TMSError(f"TMS {method} {path} failed after {MAX_ATTEMPTS} attempts", status=None)

    async def _sleep(self, seconds: float) -> None:
        import asyncio
        await asyncio.sleep(seconds)

    # --- Auth ---

    async def create_tenant(self, name: str) -> dict:
        return await self._request(None, "POST", "/v1/sandbox/tenants", json_body={"name": name})

    # --- Reads ---

    async def list_ndr_page(self, api_key: str, status: str = "open", page: int = 1, per_page: int = 50,
                             awb: str | None = None) -> dict:
        params = {"status": status, "page": page, "per_page": per_page}
        if awb:
            params["awb"] = awb
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return await self._request(api_key, "GET", f"/v1/ndr?{query}")

    async def list_all_ndr(self, api_key: str, status: str = "open", max_pages: int = 40) -> list[dict]:
        """Generic paginated list: follows the sandbox's `next_page` cursor automatically."""
        all_items: list[dict] = []
        page = 1
        pages_fetched = 0
        while True:
            res = await self.list_ndr_page(api_key, status=status, page=page)
            all_items.extend(res.get("data", []))
            pages_fetched += 1
            if not res.get("next_page") or pages_fetched >= max_pages:
                if pages_fetched >= max_pages and res.get("next_page"):
                    logger.warning("list_all_ndr: hit max_pages=%s with more pages remaining", max_pages)
                break
            page = res["next_page"]
        return all_items

    async def get_ndr(self, api_key: str, awb: str) -> dict | None:
        res = await self.list_ndr_page(api_key, status="open", page=1, awb=awb)
        data = res.get("data", [])
        if data:
            return data[0]
        closed = await self.list_ndr_page(api_key, status="closed", page=1, awb=awb)
        data = closed.get("data", [])
        return data[0] if data else None

    async def get_shipment(self, api_key: str, awb: str) -> dict:
        return await self._request(api_key, "GET", f"/v1/shipments/{awb}")

    async def check_pincode(self, api_key: str, pincode: str) -> dict:
        return await self._request(api_key, "GET", f"/v1/pincodes/{pincode}")

    # --- Idempotent write-back ---

    async def write_back(self, api_key: str, operation_type: str, shipment_awb: str, path: str,
                          payload: dict) -> dict:
        """Idempotent mutating call. See app/db/README.md for the full pattern."""
        idem_key = make_idempotency_key(operation_type, shipment_awb, payload)

        async with session_scope() as session:
            existing = await session.get(IdempotencyKey, idem_key)
            if existing and existing.status == "succeeded":
                logger.info("idempotent replay, skipping TMS call: %s", idem_key)
                return existing.result

        headers = {"Idempotency-Key": idem_key}
        try:
            result = await self._request(api_key, "POST", path, json_body=payload, headers=headers, is_write=True)
        except TMSError as exc:
            if exc.status is not None and exc.status < 500:
                raise
            # Ambiguous failure (timeout, or 5xx that may have still applied):
            # reconcile via a read before ever retrying the mutation itself.
            logger.warning("write_back ambiguous failure for %s, reconciling via read", idem_key)
            current = await self.get_ndr(api_key, shipment_awb) or await self.get_shipment(api_key, shipment_awb)
            if current and self._write_reflected(operation_type, current):
                result = current
            else:
                result = await self._request(api_key, "POST", path, json_body=payload, headers=headers, is_write=True)

        async with session_scope() as session:
            record = await session.get(IdempotencyKey, idem_key)
            if record is None:
                record = IdempotencyKey(key=idem_key, operation_type=operation_type, shipment_awb=shipment_awb)
                session.add(record)
            record.result = result
            record.status = "succeeded"
            await session.commit()

        return result

    def _write_reflected(self, operation_type: str, current_state: dict) -> bool:
        """Best-effort check that a given outcome type is already reflected in the
        current shipment/NDR state, used only to decide whether a retry after an
        ambiguous failure is safe to skip."""
        status = (current_state or {}).get("status", "")
        if operation_type == "reschedule":
            return status in ("reattempt_scheduled", "scheduled")
        if operation_type == "address_update":
            return bool(current_state.get("address"))
        if operation_type == "prepaid_switch":
            return current_state.get("payment_mode") == "prepaid"
        return False

    async def reattempt(self, api_key: str, awb: str, date: str, slot: str, note: str = "") -> dict:
        payload = {"date": date, "slot": slot, "note": note}
        return await self.write_back(api_key, "reschedule", awb, f"/v1/shipments/{awb}/reattempt", payload)

    async def update_address(self, api_key: str, awb: str, line1: str, pincode: str, landmark: str = "",
                              city: str = "") -> dict:
        payload = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        return await self.write_back(api_key, "address_update", awb, f"/v1/shipments/{awb}/address", payload)

    async def append_landmark(self, api_key: str, awb: str, text: str) -> dict:
        payload = {"landmark": text}
        return await self.write_back(api_key, "landmark", awb, f"/v1/shipments/{awb}/address", payload)

    async def set_payment_mode_prepaid(self, api_key: str, awb: str) -> dict:
        payload = {"mode": "prepaid"}
        return await self.write_back(api_key, "prepaid_switch", awb, f"/v1/shipments/{awb}/payment-mode", payload)

    async def mark_rto(self, api_key: str, awb: str, reason: str) -> dict:
        payload = {"reason": reason}
        return await self.write_back(api_key, "rto_confirm", awb, f"/v1/shipments/{awb}/rto", payload)

    async def opt_out(self, api_key: str, awb: str) -> dict:
        payload: dict = {}
        return await self.write_back(api_key, "opt_out", awb, f"/v1/shipments/{awb}/opt-out", payload)
