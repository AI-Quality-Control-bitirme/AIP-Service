"""Validates and runs the tool calls an agent makes, and records every one of them.

Nothing reaches `CatalogData` unless the tool name is allow-listed and the arguments
validate. Every call, accepted or rejected, becomes a `ToolRecord` (the audit trail)
and one log line. Argument values are logged only for calls that succeeded, i.e.
values the catalog recognised; any other value may be text copied from the
transcript, so it is never logged (AC15). The same holds for argument names: a name
the tool does not define is recorded and logged only as `<unknown>`.
"""
import json
import logging
import time
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.tools.catalog import CatalogData, ToolError
from app.tools.specs import (
    TOOL_DEFS,
    GetAvailabilityArgs,
    GetHotelArgs,
    GetProcedureArgs,
    GetProductArgs,
    tool_specs,
)

logger = logging.getLogger("app.tools")

ErrorCode = Literal["unknown_tool", "invalid_args", "over_round_cap", "tool_error", "internal_error"]
_UNKNOWN_TOOL = "<unknown>"
_REDACTED = "<redacted>"
_UNKNOWN_ARG = "<unknown>"


class ToolRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    audit_id: str
    evaluation_id: str
    correlation_id: str | None
    caller: str
    tool: str
    args: dict[str, Any]
    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None
    error_code: ErrorCode | None = None
    duration_ms: float

    def to_llm_response(self) -> dict[str, Any]:
        if self.ok:
            return {"ok": True, "data": self.data}
        return {"ok": False, "error": self.error}


def _known_args(name: str) -> frozenset[str]:
    definition = TOOL_DEFS.get(name)
    return frozenset(definition.args_model.model_fields) if definition else frozenset()


def _redact(name: str, args: Any) -> dict[str, Any]:
    """Every value is redacted; a name the tool does not define becomes `<unknown>`."""
    if not isinstance(args, dict):
        return {}
    known = _known_args(name)
    return {(key if key in known else _UNKNOWN_ARG): _REDACTED for key in args}


def _validation_message(name: str, exc: ValidationError) -> str:
    # include_input=False keeps the offending value out of the message; unknown argument
    # names in the location are replaced, because they may be transcript text too.
    known = _known_args(name)

    def part(p: Any) -> str:
        return str(p) if isinstance(p, int) or p in known else _UNKNOWN_ARG

    return "; ".join(
        f"{'.'.join(part(p) for p in err['loc']) or 'arguments'}: {err['msg']}"
        for err in exc.errors(include_input=False)
    )


class ToolExecutor:
    def __init__(
        self,
        catalog: CatalogData,
        *,
        evaluation_id: str,
        correlation_id: str | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._catalog = catalog
        self._evaluation_id = evaluation_id
        self._correlation_id = correlation_id
        self._clock = clock
        self._records: list[ToolRecord] = []

    @property
    def records(self) -> tuple[ToolRecord, ...]:
        return tuple(self._records)

    @property
    def tools(self) -> frozenset[str]:
        """The tools this company can answer."""
        return self._catalog.tools

    def tool_specs(self) -> tuple[dict[str, Any], ...]:
        """Only the tools this company can answer are offered to the LLM."""
        return tuple(spec for spec in tool_specs() if spec["name"] in self.tools)

    def reject(self, name: str, args: Any, caller: str, code: ErrorCode, message: str) -> ToolRecord:
        """Record a call that was refused before dispatch (not allow-listed, over a cap, ...)."""
        return self._add(
            caller=caller,
            tool=name if name in TOOL_DEFS else _UNKNOWN_TOOL,
            args=_redact(name, args),
            ok=False,
            error=message,
            error_code=code,
            duration_ms=0.0,
        )

    async def execute(self, name: str, args: Any, caller: str) -> ToolRecord:
        definition = TOOL_DEFS.get(name)
        if definition is None:
            return self.reject(name, args, caller, "unknown_tool", "Unknown or not permitted tool.")
        try:
            validated = definition.args_model.model_validate(args)
        except ValidationError as exc:
            return self.reject(name, args, caller, "invalid_args", _validation_message(name, exc))

        clean_args = validated.model_dump(mode="json", exclude_none=True)
        start = self._clock()
        try:
            data = await self._dispatch(name, validated)
        except ToolError as exc:
            return self._add(
                caller=caller, tool=name, args=clean_args, ok=False, error=str(exc),
                error_code="tool_error", duration_ms=(self._clock() - start) * 1000,
            )
        except Exception as exc:
            # The run still stops (adapter contract), but the attempted call stays in the audit
            # trail. Only the class name is kept: the message may hold anything.
            self._add(
                caller=caller, tool=name, args=clean_args, ok=False, error=type(exc).__name__,
                error_code="internal_error", duration_ms=(self._clock() - start) * 1000,
            )
            raise
        return self._add(
            caller=caller, tool=name, args=clean_args, ok=True, data=data,
            duration_ms=(self._clock() - start) * 1000,
        )

    async def _dispatch(self, name: str, args: BaseModel) -> dict[str, Any]:
        match args:
            case GetProductArgs():
                return await self._catalog.get_product(args.product_id)
            case GetAvailabilityArgs():
                guests = {k: v for k, v in args.model_dump(exclude_none=True).items() if k in ("adults", "child_ages")}
                return await self._catalog.get_availability(args.product_id, args.arrival, args.departure, **guests)
            case GetHotelArgs():
                return await self._catalog.get_hotel(args.hotel_id)
            case GetProcedureArgs():
                return await self._catalog.get_procedure(args.call_type)
        raise AssertionError(f"no dispatch for {name}")

    def _add(self, **fields: Any) -> ToolRecord:
        record = ToolRecord(
            audit_id=f"{self._evaluation_id}-{len(self._records) + 1}",
            evaluation_id=self._evaluation_id,
            correlation_id=self._correlation_id,
            **fields,
        )
        self._records.append(record)
        self._log(record)
        return record

    def _log(self, record: ToolRecord) -> None:
        line = (
            f"tool_call evaluation_id={record.evaluation_id} correlation_id={record.correlation_id} "
            f"audit_id={record.audit_id} caller={record.caller} tool={record.tool} ok={record.ok} "
            f"error_code={record.error_code} duration_ms={record.duration_ms:.1f}"
        )
        if record.ok:
            line += f" args={json.dumps(record.args, ensure_ascii=False)}"
            line += f" result={json.dumps(record.data, ensure_ascii=False)}"
        else:
            line += f" arg_names={','.join(sorted(record.args))}"
        logger.info(line)
