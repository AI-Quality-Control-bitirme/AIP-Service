"""The one LLM <-> tool loop that agents share.

It joins the tool executor (which validates and records every call) with the LLM
client (which only carries messages). The loop is bounded: a fixed number of tool
rounds, a cap on calls per round, and a last request that cannot ask for tools.
It knows nothing about any particular agent.
"""

import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.llm.client import LLMClient
from app.llm.errors import LLMError
from app.llm.types import Message, ToolResultMessage, ToolSpec
from app.tools.executor import ToolExecutor, ToolRecord

MAX_TOOL_ROUNDS_LIMIT = 3
MAX_CALLS_PER_ROUND = 8
_OVER_CAP_MESSAGE = "Too many tool calls in one round; this call was not run."


class LoopUsage(BaseModel):
    """What the whole loop cost, for logging and versioning (UC08, AC14)."""

    model_config = ConfigDict(frozen=True)

    provider: str
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    llm_latency_s: float
    retries: int
    wall_s: float


class ToolLoopResult(BaseModel):
    """The final text (may be empty), the rounds used and the tool calls made by this run."""

    model_config = ConfigDict(frozen=True)

    text: str
    rounds: int
    records: tuple[ToolRecord, ...]
    usage: LoopUsage
    messages: tuple[Message, ...] = ()


async def run_tool_loop(
    llm: LLMClient,
    executor: ToolExecutor,
    *,
    caller: str,
    system: str,
    prompt: str,
    json_schema: dict[str, Any],
    max_tool_rounds: int = MAX_TOOL_ROUNDS_LIMIT,
    schema_in_tool_rounds: bool = False,
    clock: Callable[[], float] = time.perf_counter,
) -> ToolLoopResult:
    """Ask the LLM, run the tools it asks for, and repeat for at most `max_tool_rounds` rounds.

    Request number `max_tool_rounds + 1` is always sent with tools closed and `json_schema`
    set, so the loop ends with a final answer. The schema is withheld in the earlier rounds
    unless `schema_in_tool_rounds` is set (some providers cannot combine it with tools).
    """
    if not 0 <= max_tool_rounds <= MAX_TOOL_ROUNDS_LIMIT:
        raise ValueError(f"max_tool_rounds must be between 0 and {MAX_TOOL_ROUNDS_LIMIT}")

    started = clock()
    first_record = len(executor.records)
    specs = (
        tuple(ToolSpec(**spec) for spec in executor.tool_specs()) if max_tool_rounds > 0 else ()
    )
    messages: list[Message] = []
    responses = []

    for round_no in range(1, max_tool_rounds + 2):
        tools_open = round_no <= max_tool_rounds
        schema = json_schema if (not tools_open or schema_in_tool_rounds or not specs) else None
        try:
            response = await llm.converse(
                system, prompt, messages=messages, tools=specs, allow_tool_calls=tools_open, json_schema=schema
            )
        except LLMError as exc:
            if responses:
                # The earlier rounds were paid for even though the loop failed (AC14).
                exc.usage = _usage(responses, started, clock)
            raise
        responses.append(response)

        if response.tool_calls and tools_open:
            results: list[ToolResultMessage] = []
            for index, call in enumerate(response.tool_calls):
                if index < MAX_CALLS_PER_ROUND:
                    record = await executor.execute(call.name, call.args, caller)
                else:
                    record = executor.reject(call.name, call.args, caller, "over_round_cap", _OVER_CAP_MESSAGE)
                results.append(
                    ToolResultMessage(call_id=call.id, name=call.name, response=record.to_llm_response())
                )
            messages += [response.as_message(), *results]
            continue

        return ToolLoopResult(
            text=response.text,
            rounds=round_no,
            records=executor.records[first_record:],
            usage=_usage(responses, started, clock),
            messages=tuple(messages),
        )

    raise AssertionError("unreachable")  # the last round has tools closed, so it always returns


def _usage(responses: list[Any], started: float, clock: Callable[[], float]) -> LoopUsage:
    last = responses[-1]
    return LoopUsage(
        provider=last.provider,
        model=last.model,
        requests=len(responses),
        input_tokens=sum(r.input_tokens for r in responses),
        output_tokens=sum(r.output_tokens for r in responses),
        llm_latency_s=sum(r.latency_s for r in responses),
        retries=sum(r.retries for r in responses),
        wall_s=max(clock() - started, 0.0),
    )
