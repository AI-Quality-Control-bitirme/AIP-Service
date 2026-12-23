from typing import get_args

import pytest
from pydantic import ValidationError

from app.companies.profile import ToolName
from app.tools.specs import GetAvailabilityArgs, TOOL_DEFS, tool_specs

VALID = {"product_id": "DLX-NRF", "arrival_date": "2026-11-14", "departure_date": "2026-11-16"}


def test_availability_args_accept_valid_dates():
    args = GetAvailabilityArgs.model_validate(VALID)

    assert (args.departure - args.arrival).days == 2


@pytest.mark.parametrize(
    "override",
    [
        {"arrival_date": "2026-11-16", "departure_date": "2026-11-14"},
        {"arrival_date": "2026-11-14", "departure_date": "2026-11-14"},
        {"arrival_date": "2026-11-01", "departure_date": "2026-12-02"},  # 31 nights
        {"arrival_date": "14.11.2026"},
        {"arrival_date": 1794787200},
        {"arrival_date": "2026-13-45"},
        {"extra": "x"},
    ],
)
def test_availability_args_reject(override):
    with pytest.raises(ValidationError):
        GetAvailabilityArgs.model_validate({**VALID, **override})


def test_availability_args_accept_30_nights():
    GetAvailabilityArgs.model_validate({**VALID, "arrival_date": "2026-11-01", "departure_date": "2026-12-01"})


def test_tool_specs_names():
    specs = tool_specs()

    assert {s["name"] for s in specs} == {"get_product", "get_availability", "get_hotel", "get_procedure"}
    assert set(TOOL_DEFS) == {s["name"] for s in specs}
    assert all(s["parameters"]["type"] == "object" and s["description"] for s in specs)


def test_a_company_can_give_an_address_for_every_tool():
    assert set(get_args(ToolName)) == set(TOOL_DEFS)
