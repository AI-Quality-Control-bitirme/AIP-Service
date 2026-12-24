"""Backfill: make sure every mandatory catalog lookup exists after the LLM's own tool calls.

The lookups are get_product and get_availability for each matched product, get_hotel for
each of their hotels when the company gave an address for it, and get_procedure for the
call type. A successful LLM lookup with the same arguments is
reused; a missing one is run once (caller "precheck:backfill"). Each lookup ends as
ok, failed (with a flag) or skipped (missing input). Successful LLM lookups that match
no mandatory lookup are returned as extra lookups. Flags name the tool and ID only.
"""

import json
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.agents.precheck.schema import PrecheckExtraction
from app.tools.executor import ToolExecutor, ToolRecord

BACKFILL_CALLER = "precheck:backfill"


class Lookup(BaseModel):
    """One lookup and its outcome. `error` is the record's error code, not free text."""

    model_config = ConfigDict(frozen=True)

    tool: str
    args: dict[str, Any]
    status: Literal["ok", "failed", "skipped"]
    data: dict[str, Any] | None
    error: str | None
    audit_id: str | None


class CompanyData(BaseModel):
    """The mandatory lookups for the final answer. A null call type has no procedure."""

    model_config = ConfigDict(frozen=True)

    products: tuple[Lookup, ...]
    availability: tuple[Lookup, ...]
    hotels: tuple[Lookup, ...] = ()
    procedure: Lookup | None


def _key(tool: str, args: dict[str, Any]) -> tuple[str, str]:
    return tool, json.dumps(args, sort_keys=True)


def _from_record(record: ToolRecord, args: dict[str, Any]) -> Lookup:
    if record.ok:
        return Lookup(
            tool=record.tool, args=record.args, status="ok", data=record.data, error=None,
            audit_id=record.audit_id,
        )
    return Lookup(
        tool=record.tool, args=args, status="failed", data=None, error=record.error_code,
        audit_id=record.audit_id,
    )


async def backfill(
    extraction: PrecheckExtraction, executor: ToolExecutor, hotel_ids: Mapping[str, str | None]
) -> tuple[CompanyData, tuple[Lookup, ...], tuple[str, ...]]:
    """Return the company data, the extra lookups and the flags. Uses only the records
    the executor holds when called, so it must be a per-run executor. `hotel_ids`: hotel of each product."""
    llm_records = executor.records
    reusable: dict[tuple[str, str], ToolRecord] = {}
    for record in llm_records:
        if record.ok:
            reusable.setdefault(_key(record.tool, record.args), record)
    wanted: set[tuple[str, str]] = set()
    flags: list[str] = []

    async def lookup(tool: str, args: dict[str, Any], label: str) -> Lookup:
        key = _key(tool, args)
        wanted.add(key)
        record = reusable.get(key)
        if record is None:
            record = await executor.execute(tool, args, BACKFILL_CALLER)
        result = _from_record(record, args)
        if result.status == "failed":
            flags.append(f"{tool}: lookup failed ({result.error}) for {label}")
        return result

    product_ids = list(dict.fromkeys(p.product_id for p in extraction.products if p.product_id))
    products = [await lookup("get_product", {"product_id": pid}, f"product_id {pid}") for pid in product_ids]

    stay = extraction.stay
    availability: list[Lookup] = []
    if stay.arrival_date is None or stay.departure_date is None:
        availability = [
            Lookup(
                tool="get_availability", args={"product_id": pid}, status="skipped", data=None,
                error=None, audit_id=None,
            )
            for pid in product_ids
        ]
        if availability:
            flags.append("availability: skipped, stay dates unknown")
    else:
        for pid in product_ids:
            args = {
                "product_id": pid,
                "arrival_date": stay.arrival_date.isoformat(),
                "departure_date": stay.departure_date.isoformat(),
            }
            if stay.adults:
                args.update(adults=stay.adults, child_ages=stay.child_ages or [])
            availability.append(await lookup("get_availability", args, f"product_id {pid}"))

    hotels: list[Lookup] = []
    if "get_hotel" in executor.tools and product_ids:
        wanted_hotels = dict.fromkeys(hotel_id for pid in product_ids if (hotel_id := hotel_ids.get(pid)))
        hotels = [await lookup("get_hotel", {"hotel_id": hid}, f"hotel_id {hid}") for hid in wanted_hotels]
        if not hotels:
            flags.append("get_hotel: skipped, hotel ID unknown")

    procedure = None
    if extraction.call_type is not None:
        procedure = await lookup(
            "get_procedure", {"call_type": extraction.call_type}, f"call_type {extraction.call_type}"
        )

    extra = tuple(
        _from_record(r, r.args) for r in llm_records if r.ok and _key(r.tool, r.args) not in wanted
    )
    data = CompanyData(
        products=tuple(products), availability=tuple(availability), hotels=tuple(hotels), procedure=procedure
    )
    return data, extra, tuple(flags)
