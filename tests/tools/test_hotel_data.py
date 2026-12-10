from datetime import date
from pathlib import Path

import pytest

from app.tools import hotel_data
from app.tools.hotel_data import HotelData, ToolError

pytestmark = pytest.mark.anyio


async def test_catalog_version_and_company(hotel):
    assert hotel.catalog_version == "v1"
    assert hotel.company_name == "Ege Mavi Otel"


async def test_list_products(hotel):
    products = await hotel.list_products()
    assert sorted(p.product_id for p in products) == [
        "DLX-FLEX", "DLX-NRF", "FAM-FLEX", "STD-FLEX", "STD-NRF",
    ]
    assert all(p.room_name and p.rate_plan_name for p in products)


async def test_get_product_nrf_discount(hotel):
    product = await hotel.get_product("DLX-NRF")
    assert set(product) == {
        "product_id", "room_type", "room_name", "view", "max_guests", "rate_plan",
        "rate_plan_name", "weekday_price_per_night", "weekend_price_per_night",
        "weekend_nights", "currency", "breakfast_included",
        "breakfast_addon_per_person_per_night", "cancellation", "modification",
    }
    assert product["weekend_price_per_night"] == 3230


async def test_availability_t01_totals(hotel):
    flex = await hotel.get_availability("DLX-FLEX", date(2026, 11, 14), date(2026, 11, 16))
    nrf = await hotel.get_availability("DLX-NRF", date(2026, 11, 14), date(2026, 11, 16))
    assert flex["total_price_one_room"] == 7000
    assert nrf["total_price_one_room"] == 5950
    assert flex["arrival_date"] == "2026-11-14"
    first = flex["nights"][0]
    assert first["night_of"] == "2026-11-14"
    assert first["weekday"] == "Saturday"
    assert first["weekend"] is True


async def test_availability_empty_range_has_no_nights(hotel):
    result = await hotel.get_availability("DLX-FLEX", date(2026, 11, 14), date(2026, 11, 14))
    assert result["nights"] == []
    assert result["total_price_one_room"] == 0


def test_weekend_not_locale_based():
    assert "strftime" not in Path(hotel_data.__file__).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "call",
    [
        lambda h: h.get_product("XXX"),
        lambda h: h.get_availability("XXX", date(2026, 11, 14), date(2026, 11, 16)),
        lambda h: h.get_procedure("refund"),
    ],
)
async def test_unknown_ids_raise_tool_error(hotel, call):
    with pytest.raises(ToolError):
        await call(hotel)


def test_fixture_satisfies_protocol(hotel):
    assert isinstance(hotel, HotelData)


async def test_results_do_not_share_catalog_lists(hotel):
    product = await hotel.get_product("DLX-NRF")
    product["weekend_nights"].clear()
    procedure = await hotel.get_procedure("booking")
    procedure["required_steps"].clear()

    assert (await hotel.get_product("DLX-NRF"))["weekend_nights"]
    assert (await hotel.get_procedure("booking"))["required_steps"]
