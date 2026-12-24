import json
import threading
from datetime import date
from pathlib import Path

import pytest

from app.agents.precheck.rules import CALL_TYPES
from app.tools import catalog
from app.tools.catalog import HttpCatalogData, CatalogData, ToolError
from tests.support import http_server, tool_endpoints

pytestmark = pytest.mark.anyio


async def test_catalog_version_and_company(ota):
    assert ota.catalog_version == "v1"
    assert ota.company_name == "Ege Mavi Seyahat"


async def test_list_products(ota):
    products = await ota.list_products()
    assert sorted(p.product_id for p in products) == [
        "DLX-FLEX", "DLX-NRF", "FAM-FLEX", "STD-FLEX", "STD-NRF",
    ]
    assert all(p.hotel_name and p.room_name and p.rate_plan_name for p in products)


async def test_get_product_nrf_discount(ota):
    product = await ota.get_product("DLX-NRF")
    assert set(product) == {
        "product_id", "hotel_id", "hotel_name", "region", "room_type", "room_name", "view", "max_guests", "rate_plan",
        "rate_plan_name", "weekday_price_per_night", "weekend_price_per_night",
        "weekend_nights", "currency", "breakfast_included",
        "breakfast_addon_per_person_per_night", "cancellation", "modification",
    }
    assert product["weekend_price_per_night"] == 3230


async def test_availability_t01_totals(ota):
    flex = await ota.get_availability("DLX-FLEX", date(2026, 11, 14), date(2026, 11, 16))
    nrf = await ota.get_availability("DLX-NRF", date(2026, 11, 14), date(2026, 11, 16))
    assert flex["total_price_one_room"] == 7000
    assert nrf["total_price_one_room"] == 5950
    assert flex["arrival_date"] == "2026-11-14"
    first = flex["nights"][0]
    assert first["night_of"] == "2026-11-14"
    assert first["weekday"] == "Saturday"
    assert first["weekend"] is True


async def test_availability_empty_range_has_no_nights(ota):
    result = await ota.get_availability("DLX-FLEX", date(2026, 11, 14), date(2026, 11, 14))
    assert result["nights"] == []
    assert result["total_price_one_room"] == 0


def test_weekend_not_locale_based():
    assert "strftime" not in Path(catalog.__file__).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "call",
    [
        lambda h: h.get_product("XXX"),
        lambda h: h.get_availability("XXX", date(2026, 11, 14), date(2026, 11, 16)),
        lambda h: h.get_procedure("refund"),
        lambda h: h.get_hotel("XXX"),
    ],
)
async def test_unknown_ids_raise_tool_error(ota, call):
    with pytest.raises(ToolError):
        await call(ota)


def test_fixture_satisfies_protocol(ota):
    assert isinstance(ota, CatalogData)


async def test_results_do_not_share_catalog_lists(ota):
    product = await ota.get_product("DLX-NRF")
    product["weekend_nights"].clear()
    procedure = await ota.get_procedure("booking")
    procedure["required_steps"].clear()

    assert (await ota.get_product("DLX-NRF"))["weekend_nights"]
    assert (await ota.get_procedure("booking"))["required_steps"]


PRODUCT = {"product_id": "DLX-NRF", "hotel_name": "Ege Mavi Otel", "room_name": "Deluxe", "rate_plan_name": "İadesiz"}


def ota_api(path, headers):
    if path == "/v1/products":
        return 200, {"data_version": "v2", "products": [PRODUCT]}
    if path == "/v1/products/DLX-NRF/availability?arrival_date=2026-11-14&departure_date=2026-11-16":
        return 200, {"data_version": "v2", "total_price_one_room": 5950}
    if path == "/v1/products/XXX":
        return 404, {"detail": "Unknown product_id: XXX"}
    return 500, {}


def http_ota(url, endpoints=None, private_hosts=None, **options):
    """The test server is on a private address, so it must be allowed by name."""
    allowed = frozenset({url.removeprefix("http://")}) if private_hosts is None else private_hosts
    return HttpCatalogData(endpoints or tool_endpoints(url), company_name="Rezona", private_hosts=allowed, **options)


async def test_http_ota_calls_the_addresses_of_the_tools():
    with http_server(ota_api) as (url, _):
        ota = http_ota(url)
        assert isinstance(ota, CatalogData)
        [product] = await ota.list_products()
        stay = await ota.get_availability("DLX-NRF", date(2026, 11, 14), date(2026, 11, 16))
    assert (product.hotel_name, ota.catalog_version, ota.company_name) == ("Ege Mavi Otel", "v2", "Rezona")
    assert stay == {"total_price_one_room": 5950}


async def test_http_ota_follows_a_different_path_layout():
    """The company's API decides the paths; the list is what stands before the product ID."""
    with http_server(lambda path, headers: (200, {"products": [PRODUCT]})) as (url, requests):
        ota = http_ota(url, {"get_availability": f"{url}/api/rooms/{{oda}}/dates"})
        await ota.list_products()
        await ota.get_availability("DLX-NRF", date(2026, 11, 14), date(2026, 11, 16))
    assert [path for path, _ in requests] == [
        "/api/rooms", "/api/rooms/DLX-NRF/dates?arrival_date=2026-11-14&departure_date=2026-11-16",
    ]


async def test_http_ota_unknown_product_is_a_tool_error_and_a_failure_is_not():
    with http_server(ota_api) as (url, _):
        ota = http_ota(url)
        with pytest.raises(ToolError, match="Unknown product_id: XXX"):
            await ota.get_product("XXX")
        with pytest.raises(RuntimeError, match="company API HTTP 500"):
            await ota.get_procedure("booking")
    with pytest.raises(RuntimeError, match="company API unavailable"):
        await ota.list_products()


async def test_a_tool_without_an_address_is_not_offered_and_has_no_data():
    ota = HttpCatalogData({}, company_name="Rezona")
    assert ota.tools == frozenset()
    assert await ota.list_products() == ()
    with pytest.raises(ToolError, match="no address for get_procedure"):
        await ota.get_procedure("booking")


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
async def test_a_company_cannot_point_a_tool_at_an_internal_service(host):
    """Company admins type the addresses, so an address inside our network must not be called."""
    with http_server(ota_api) as (url, requests):
        internal = url.replace("127.0.0.1", host)
        for allowed in (frozenset(), frozenset({"127.0.0.1:1"})):
            with pytest.raises(RuntimeError, match="PrivateAddressError"):
                await http_ota(internal, private_hosts=allowed).get_product("DLX-NRF")
    assert requests == []


async def test_http_ota_accepts_a_product_without_a_hotel_name():
    """An agency API that is still on data version v1 does not send it."""
    old = {key: value for key, value in PRODUCT.items() if key != "hotel_name"}
    with http_server(lambda path, headers: (200, {"data_version": "v1", "products": [old]})) as (url, _):
        [product] = await http_ota(url).list_products()
    assert product.hotel_name is None


# What the mock OTA API answered for the catalog of the fixture. Recorded, so no test needs the API.
RECORDED = json.loads((Path(__file__).parents[1] / "fixtures" / "ota_api_v1_responses.json").read_text(encoding="utf-8"))
STAY = (date(2026, 11, 14), date(2026, 11, 16))


def recorded_api(path, headers):
    return RECORDED[path]["status"], RECORDED[path]["body"]


async def test_http_ota_answers_like_the_fixture_for_every_method(ota):
    with http_server(recorded_api) as (url, _):
        http = http_ota(url)
        products = await http.list_products()
        assert products == await ota.list_products()
        assert http.catalog_version == ota.catalog_version == "v1"
        for item in products:
            assert await http.get_product(item.product_id) == await ota.get_product(item.product_id)
            assert await http.get_availability(item.product_id, *STAY) == await ota.get_availability(item.product_id, *STAY)
            assert await http.get_hotel(item.hotel_id) == await ota.get_hotel(item.hotel_id)
        for call_type in CALL_TYPES:
            assert await http.get_procedure(call_type) == await ota.get_procedure(call_type)


@pytest.mark.parametrize(
    ("call", "detail"),
    [
        (lambda h: h.get_product("XXX"), "Unknown product_id: XXX"),
        (lambda h: h.get_availability("XXX", *STAY), "Unknown product_id: XXX"),
        (lambda h: h.get_procedure("refund"), "Unknown call_type: refund"),
        (lambda h: h.get_hotel("XXX"), "Unknown hotel_id: XXX"),
        (lambda h: h.get_availability("DLX-NRF", STAY[1], STAY[0]), "departure_date must be after arrival_date"),
        (lambda h: h.get_availability("DLX-NRF", STAY[0], date(2027, 11, 14)), "the stay may be at most 30 nights"),
    ],
)
async def test_unknown_ids_and_invalid_input_are_tool_errors_with_the_message_of_the_api(call, detail):
    with http_server(recorded_api) as (url, _), pytest.raises(ToolError) as caught:
        await call(http_ota(url))
    assert str(caught.value) == detail


async def test_a_422_with_a_list_of_problems_is_a_tool_error_too():
    """FastAPI answers this way when it cannot read a value. The list may repeat the value."""
    body = {"detail": [{"loc": ["query", "arrival_date"], "msg": "bad", "input": "Ayse"}]}
    with http_server(lambda path, headers: (422, body)) as (url, _), pytest.raises(ToolError) as caught:
        await http_ota(url).get_product("DLX-NRF")
    assert str(caught.value) == "the company API refused the input"


@pytest.mark.parametrize("status", [500, 503, 401])
async def test_a_failing_api_aborts_the_run_without_a_second_try(status):
    with http_server(lambda path, headers: (status, {"detail": "x"})) as (url, requests):
        with pytest.raises(RuntimeError, match=f"company API HTTP {status}"):
            await http_ota(url).get_product("DLX-NRF")
    assert len(requests) == 1


async def test_a_timeout_aborts_the_run():
    release = threading.Event()

    def slow(path, headers):
        release.wait(5)
        return 200, {}

    with http_server(slow) as (url, _):
        ota = http_ota(url, timeout_s=0.05)
        with pytest.raises(RuntimeError, match="company API unavailable: TimeoutError"):
            await ota.get_product("DLX-NRF")
        release.set()


async def test_data_that_changes_during_the_evaluation_aborts_the_run():
    """Otherwise one evaluation would judge the representative with two price lists."""
    def updated(path, headers):
        return 200, {"data_version": "v1" if path == "/v1/products" else "v2", "products": [PRODUCT]}

    with http_server(updated) as (url, _):
        ota = http_ota(url)
        await ota.list_products()
        with pytest.raises(RuntimeError, match="changed during the evaluation: 'v1', then 'v2'"):
            await ota.get_product("DLX-NRF")


async def test_the_first_answer_sets_the_version_when_there_is_no_product_list():
    versions = iter(["v1", "v2"])
    with http_server(lambda path, headers: (200, {"data_version": next(versions)})) as (url, _):
        ota = http_ota(url)
        await ota.get_procedure("booking")
        assert ota.catalog_version == "v1"
        with pytest.raises(RuntimeError, match="changed during the evaluation"):
            await ota.get_procedure("booking")


async def test_an_api_without_a_version_is_not_checked():
    with http_server(lambda path, headers: (200, {"products": [PRODUCT]})) as (url, _):
        ota = http_ota(url)
        await ota.list_products()
        await ota.get_product("DLX-NRF")
    assert ota.catalog_version == "unknown"


async def test_http_ota_sends_each_child_age():
    with http_server(lambda path, headers: (200, {})) as (url, requests):
        await http_ota(url).get_availability(
            "1001", date(2027, 1, 1), date(2027, 1, 2), adults=2, child_ages=[0, 8]
        )
    assert requests[0][0].endswith("&adults=2&child_ages=0&child_ages=8")
