import asyncio
import time
from collections import defaultdict


class KeyedTokenBucketLimiter:
    """Token-bucket rate limiter, keyed by API key, shared across all calls that key makes.

    Capped at `rate_per_minute` tokens/minute. A caller that has no tokens left
    awaits until one refills, rather than firing the request and hoping (the
    brief's stated 30 req/min sandbox limit is treated as a hard budget, not just
    a signal to react to via 429s).
    """

    def __init__(self, rate_per_minute: int = 30) -> None:
        self.rate_per_minute = rate_per_minute
        self.capacity = rate_per_minute
        self._tokens: dict[str, float] = defaultdict(lambda: float(self.capacity))
        self._last_refill: dict[str, float] = defaultdict(time.monotonic)
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    def _refill(self, key: str) -> None:
        now = time.monotonic()
        elapsed = now - self._last_refill[key]
        refill_rate = self.rate_per_minute / 60.0
        self._tokens[key] = min(self.capacity, self._tokens[key] + elapsed * refill_rate)
        self._last_refill[key] = now

    async def acquire(self, key: str) -> None:
        lock = self._locks[key]
        async with lock:
            while True:
                self._refill(key)
                if self._tokens[key] >= 1:
                    self._tokens[key] -= 1
                    return
                deficit = 1 - self._tokens[key]
                wait_s = deficit / (self.rate_per_minute / 60.0)
                await asyncio.sleep(min(wait_s, 2.0))
