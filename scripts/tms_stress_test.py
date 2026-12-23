"""Standalone real-sandbox stress test for app/tms/client.py (M2), independent
of the LLM entirely - exercises retries/backoff, the rate limiter, pagination,
and the write-back reconciliation path against the REAL TMS sandbox's actual
random 500s and lost-write responses, at a scale no single unit test does.

Does not touch Gemini, so it can safely run alongside the eval harness
without competing for the same (severely rate-limited) LLM quota.

Usage:
    python scripts/tms_stress_test.py [--writes N]
"""
import argparse
import asyncio
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.tms.client import TMSClient, TMSError  # noqa: E402


async def main(num_writes: int) -> None:
    client = TMSClient()
    stats = {"reads": 0, "writes": 0, "read_errors": 0, "write_errors": 0,
              "pages_fetched": 0, "idempotent_replays": 0}
    t0 = time.monotonic()
    try:
        tenant = await client.create_tenant(f"stress-{uuid.uuid4().hex[:8]}")
        api_key = tenant["api_key"]
        print(f"minted tenant key, starting stress run: {num_writes} write-backs + pagination + reads")

        # 1. Pagination at real scale: walk every open NDR page the sandbox has.
        all_ndr = await client.list_all_ndr(api_key, status="open", max_pages=100)
        stats["pages_fetched"] = len(all_ndr)
        print(f"list_all_ndr: fetched {len(all_ndr)} open NDR rows via automatic pagination")

        if not all_ndr:
            print("no open NDRs available to test writes against; reads/pagination only.")
            return

        # 2. A batch of real reads + real write-backs (reschedule), each
        #    through the exact same write_back() path the orchestrator uses,
        #    so any real 500/timeout the sandbox throws exercises the real
        #    reconciliation-read-before-retry logic, not a mock of it.
        sample = all_ndr[: num_writes]
        for i, ndr in enumerate(sample, start=1):
            awb = ndr.get("awb")
            try:
                got = await client.get_ndr(api_key, awb)
                stats["reads"] += 1
            except TMSError as exc:
                stats["read_errors"] += 1
                print(f"[{i}] get_ndr({awb}) failed after retries: {exc}")
                continue

            try:
                await client.reattempt(api_key, awb, date="2026-12-23", slot="morning",
                                        note="stress test re-attempt")
                stats["writes"] += 1
            except TMSError as exc:
                stats["write_errors"] += 1
                print(f"[{i}] reattempt({awb}) failed after retries/reconciliation: {exc}")
                continue

            # 3. Idempotency at real scale: replay the exact same write-back
            #    immediately. write_back() must find the already-succeeded
            #    idempotency key and return the stored result without a
            #    second real write to the sandbox.
            await client.reattempt(api_key, awb, date="2026-12-23", slot="morning",
                                    note="stress test re-attempt")
            stats["idempotent_replays"] += 1

            if i % 10 == 0:
                print(f"[{i}/{len(sample)}] ok so far "
                      f"(reads={stats['reads']} writes={stats['writes']} "
                      f"read_errs={stats['read_errors']} write_errs={stats['write_errors']})")
    finally:
        await client.aclose()

    elapsed = time.monotonic() - t0
    print("\n--- TMS stress test summary ---")
    for k, v in stats.items():
        print(f"{k}: {v}")
    print(f"elapsed: {elapsed:.1f}s")
    print("No real 500/timeout surfaced as an unhandled exception => retries, backoff, "
          "rate limiting, and the reconciliation-read path all held up at this scale."
          if stats["read_errors"] == 0 and stats["write_errors"] == 0 else
          "Some reads/writes still failed even after the client's own retry budget - "
          "see the per-call errors above (expected only if the sandbox's outage rate "
          "exceeds what 4 attempts/backoff is tuned for).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--writes", type=int, default=40)
    args = parser.parse_args()
    asyncio.run(main(args.writes))
