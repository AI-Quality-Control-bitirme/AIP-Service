"""Which evaluations are waiting for the rate limit of the LLM provider right now.

Kept in memory: the evaluation runs inside its own HTTP request, so a restart ends both.
"""

import math
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager


class RateLimitWaits:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._until: dict[str, float] = {}

    @contextmanager
    def track(self, call_id: str) -> Iterator[Callable[[float | None], None]]:
        """Gives the callback for `LLMClient.on_rate_limit_wait`."""

        def report(delay_s: float | None) -> None:
            if delay_s is None:
                self._until.pop(call_id, None)
            else:
                self._until[call_id] = self._clock() + delay_s

        try:
            yield report
        finally:
            self._until.pop(call_id, None)

    def retry_in_s(self, call_id: str) -> int | None:
        """Seconds left, or None when this call is not waiting."""
        until = self._until.get(call_id)
        return None if until is None else max(math.ceil(until - self._clock()), 0)
