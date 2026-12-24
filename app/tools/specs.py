"""Argument models and declarations of the company catalog tools.

The models are the only gate between LLM-produced arguments and `CatalogData`:
a call is dispatched only if its arguments validate here. The declarations
(`tool_specs`) are what the LLM is told about the tools.
"""
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_NIGHTS = 30
_DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"
# Catalog-style ids only: free text from the LLM must never reach the company API or the log.
_ID_PATTERN = r"^[A-Z0-9]+(-[A-Z0-9]+)*$"


class GetProductArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: str = Field(
        min_length=1, max_length=32, pattern=_ID_PATTERN, description="Product id, e.g. DLX-NRF"
    )


class GetAvailabilityArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: str = Field(min_length=1, max_length=32, pattern=_ID_PATTERN)
    arrival_date: str = Field(pattern=_DATE_PATTERN, description="YYYY-MM-DD")
    departure_date: str = Field(pattern=_DATE_PATTERN, description="YYYY-MM-DD")
    adults: int | None = Field(None, strict=True, ge=1, le=30)
    child_ages: list[Annotated[int, Field(strict=True, ge=0, le=17)]] | None = Field(None, max_length=29)

    @model_validator(mode="after")
    def _check_dates(self) -> "GetAvailabilityArgs":
        try:
            arrival = date.fromisoformat(self.arrival_date)
            departure = date.fromisoformat(self.departure_date)
        except ValueError:
            # A fixed message: the library's text would echo the input value.
            raise ValueError("dates must be real calendar dates in YYYY-MM-DD form") from None
        if self.child_ages and not self.adults:
            raise ValueError("child ages require the adult count")
        if departure <= arrival:
            raise ValueError("departure_date must be after arrival_date")
        if (departure - arrival).days > MAX_NIGHTS:
            raise ValueError(f"the stay may be at most {MAX_NIGHTS} nights")
        return self

    @property
    def arrival(self) -> date:
        return date.fromisoformat(self.arrival_date)

    @property
    def departure(self) -> date:
        return date.fromisoformat(self.departure_date)


class GetHotelArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hotel_id: str = Field(
        min_length=1, max_length=32, pattern=_ID_PATTERN, description="The hotel_id of a product, e.g. EGE"
    )


class GetProcedureArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    call_type: Literal["enquiry", "booking", "date_change", "cancellation", "complaint"]


@dataclass(frozen=True)
class ToolDef:
    name: str
    description: str
    args_model: type[BaseModel]


TOOL_DEFS: dict[str, ToolDef] = {
    d.name: d
    for d in (
        ToolDef(
            "get_product",
            "Returns the hotel, room type, rate plan, payment terms, "
            "cancellation and modification terms of a product.",
            GetProductArgs,
        ),
        ToolDef(
            "get_availability",
            "Returns availability and price for each night between arrival_date (inclusive) "
            "and departure_date (exclusive). For dated quotes include known adults and child_ages. Check restrictions and confirmation_required before promising availability. Compare card_total, wire_total, payment.wire_discount_percent and remaining_rooms separately.",
            GetAvailabilityArgs,
        ),
        ToolDef(
            "get_hotel",
            "Returns the name, region and facilities of a hotel.",
            GetHotelArgs,
        ),
        ToolDef(
            "get_procedure",
            "Returns the mandatory call procedure steps for a call type.",
            GetProcedureArgs,
        ),
    )
}


def tool_specs() -> tuple[dict[str, Any], ...]:
    return tuple(
        {"name": d.name, "description": d.description, "parameters": d.args_model.model_json_schema()}
        for d in TOOL_DEFS.values()
    )
