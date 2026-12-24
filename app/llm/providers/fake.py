"""A provider that returns preset responses. Shared test double for the client and the agents."""

import asyncio
from collections import deque
from collections.abc import Iterable, Mapping

from app.llm.errors import LLMPermanentError
from app.llm.types import LLMRequest, ProviderOutput

FakeItem = str | ProviderOutput | BaseException


def _agent_name(request: LLMRequest) -> str | None:
    schema = request.json_schema or {}
    enum = schema.get("properties", {}).get("agent", {}).get("enum")
    if isinstance(enum, list) and len(enum) == 1 and isinstance(enum[0], str):
        return enum[0]
    return None


class FakeProvider:
    """Returns the queued items in order: a str becomes the response text, an exception is raised.

    When the queue is empty, `default_text` is returned if set; otherwise the call fails.
    `by_agent` answers a request whose JSON schema names one agent, so parallel specialists
    do not depend on call order. Every request is recorded in `requests`, including ones that raise.
    """

    name = "fake"

    def __init__(
        self,
        responses: Iterable[FakeItem] = (),
        *,
        default_text: str | None = None,
        model: str = "fake-model",
        delay_s: float = 0.0,
        by_agent: Mapping[str, FakeItem | list[FakeItem]] | None = None,
    ) -> None:
        self._queue: deque[FakeItem] = deque(responses)
        self._by_agent = {
            name: deque(item if isinstance(item, list) else [item])
            for name, item in (by_agent or {}).items()
        }
        self._default_text = default_text
        self.model = model
        self._delay_s = delay_s
        self.requests: list[LLMRequest] = []
        self._lock = asyncio.Lock()
        self.active = 0
        self.max_active = 0

    async def generate(self, request: LLMRequest) -> ProviderOutput:
        async with self._lock:
            self.requests.append(request)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            agent = _agent_name(request)
            if agent and self._by_agent.get(agent):
                item = self._by_agent[agent].popleft()
            elif self._queue:
                item = self._queue.popleft()
            elif self._default_text is not None:
                item = self._default_text
            else:
                self.active -= 1
                raise LLMPermanentError("FakeProvider has no responses left")

        try:
            if self._delay_s > 0:
                await asyncio.sleep(self._delay_s)
            if isinstance(item, BaseException):
                raise item
            if isinstance(item, ProviderOutput):
                return item
            return ProviderOutput(text=item, model=self.model, input_tokens=0, output_tokens=0)
        finally:
            async with self._lock:
                self.active -= 1
