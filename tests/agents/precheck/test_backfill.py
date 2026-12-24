from datetime import date

import pytest

from app.agents.precheck.backfill import backfill
from app.agents.precheck.schema import PrecheckExtraction, ProductMatch, Stay
from app.tools.executor import ToolExecutor
from app.tools.catalog import HttpCatalogData, load_fixture

pytestmark = pytest.mark.anyio

STAY = Stay(arrival_date=date(2026, 11, 14), departure_date=date(2026, 11, 16))
NO_STAY = Stay(arrival_date=None, departure_date=None)


def extraction(*product_ids, call_type="booking", stay=STAY) -> PrecheckExtraction:
    return PrecheckExtraction(
        call_type=call_type,
        call_type_evidence_segment_ids=("S1",),
        products=tuple(
            ProductMatch(mention="m", product_id=pid, evidence_segment_ids=("S1",)) for pid in product_ids
        ),
        stay=stay,
        flags=(),
    )


NO_HOTELS: dict[str, str | None] = {}


def make_executor(*, hotel_tool: bool = False) -> ToolExecutor:
    ota = load_fixture()
    if not hotel_tool:
        ota.tools -= {"get_hotel"}
    return ToolExecutor(ota, evaluation_id="ev-1")


def availability_args(pid="DLX-NRF", arrival="2026-11-14", departure="2026-11-16"):
    return {"product_id": pid, "arrival_date": arrival, "departure_date": departure}


async def test_backfills_missing_lookups_once():
    executor = make_executor()
    data, extra, flags = await backfill(extraction("DLX-FLEX", "DLX-NRF"), executor, NO_HOTELS)

    assert [(r.tool, r.caller) for r in executor.records] == [
        ("get_product", "precheck:backfill"),
        ("get_product", "precheck:backfill"),
        ("get_availability", "precheck:backfill"),
        ("get_availability", "precheck:backfill"),
        ("get_procedure", "precheck:backfill"),
    ]
    assert [p.status for p in data.products] == ["ok", "ok"]
    assert [a.args["product_id"] for a in data.availability] == ["DLX-FLEX", "DLX-NRF"]
    assert data.availability[0].args == availability_args("DLX-FLEX")
    assert data.availability[0].data["total_price_one_room"] == 7000
    assert data.procedure is not None and data.procedure.args == {"call_type": "booking"}
    assert extra == ()
    assert flags == ()


async def test_reuses_llm_lookup_with_same_args():
    executor = make_executor()
    llm_record = await executor.execute("get_product", {"product_id": "DLX-NRF"}, "precheck")

    data, extra, _ = await backfill(extraction("DLX-NRF"), executor, NO_HOTELS)

    assert [r.tool for r in executor.records] == ["get_product", "get_availability", "get_procedure"]
    assert data.products[0].audit_id == llm_record.audit_id
    assert extra == ()


async def test_duplicate_product_ids_one_lookup():
    executor = make_executor()
    data, _, _ = await backfill(extraction("DLX-NRF", "DLX-NRF"), executor, NO_HOTELS)

    assert len(data.products) == 1
    assert len(data.availability) == 1
    assert [r.tool for r in executor.records].count("get_product") == 1


async def test_no_dates_skips_availability_but_gets_product():
    executor = make_executor()
    data, _, flags = await backfill(extraction("DLX-FLEX", "DLX-NRF", stay=NO_STAY), executor, NO_HOTELS)

    assert [p.status for p in data.products] == ["ok", "ok"]
    assert [(a.status, a.args, a.data, a.error, a.audit_id) for a in data.availability] == [
        ("skipped", {"product_id": "DLX-FLEX"}, None, None, None),
        ("skipped", {"product_id": "DLX-NRF"}, None, None, None),
    ]
    assert "get_availability" not in [r.tool for r in executor.records]
    assert len(flags) == 1 and "availability" in flags[0]


async def test_no_product_ids_no_availability_entries_and_no_flag():
    executor = make_executor()
    data, _, flags = await backfill(extraction(None, stay=NO_STAY), executor, NO_HOTELS)

    assert data.products == () and data.availability == ()
    assert data.procedure is not None and data.procedure.status == "ok"
    assert flags == ()


async def test_null_call_type_no_procedure():
    executor = make_executor()
    data, _, _ = await backfill(extraction("DLX-NRF", call_type=None), executor, NO_HOTELS)

    assert data.procedure is None
    assert "get_procedure" not in [r.tool for r in executor.records]


async def test_extra_lookups_for_other_dates():
    executor = make_executor()
    other = await executor.execute("get_availability", availability_args(departure="2026-11-15"), "precheck")

    data, extra, _ = await backfill(extraction("DLX-NRF"), executor, NO_HOTELS)

    assert data.availability[0].args["departure_date"] == "2026-11-16"
    assert data.availability[0].audit_id != other.audit_id
    assert [(e.tool, e.status, e.audit_id) for e in extra] == [("get_availability", "ok", other.audit_id)]
    assert extra[0].args["departure_date"] == "2026-11-15"
    assert extra[0].data is not None


async def test_failed_llm_records_are_not_reused_or_extra():
    executor = make_executor()
    await executor.execute("get_product", {"product_id": "XXX"}, "precheck")
    await executor.execute("get_product", {"product_id": "DLX-NRF", "bogus": 1}, "precheck")

    data, extra, _ = await backfill(extraction("DLX-NRF"), executor, NO_HOTELS)

    assert data.products[0].status == "ok"
    assert extra == ()


async def test_failed_lookup_flagged():
    executor = make_executor()
    # "XXX" is not in the catalog: the executor answers with tool_error.
    data, _, flags = await backfill(extraction("XXX", call_type=None), executor, NO_HOTELS)

    failed = data.products[0]
    assert failed.status == "failed"
    assert failed.error == "tool_error"
    assert failed.data is None
    assert failed.audit_id == executor.records[0].audit_id
    assert data.availability[0].status == "failed"
    assert all("XXX" in f for f in flags) and len(flags) == 2
    assert any("get_product" in f for f in flags)
    assert any("get_availability" in f for f in flags)


async def test_rejected_backfill_call_is_failed():
    executor = make_executor()
    # 40 nights: the argument model rejects it before the data is touched.
    data, _, flags = await backfill(
        extraction("DLX-NRF", stay=Stay(arrival_date=date(2026, 11, 1), departure_date=date(2026, 12, 11))),
        executor,
        NO_HOTELS,
    )

    assert data.availability[0].status == "failed"
    assert data.availability[0].error == "invalid_args"
    assert any("get_availability" in f and "DLX-NRF" in f for f in flags)


async def test_audit_ids_linked():
    executor = make_executor()
    data, _, _ = await backfill(extraction("DLX-NRF"), executor, NO_HOTELS)

    ids = {r.audit_id for r in executor.records}
    entries = [*data.products, *data.availability, data.procedure]
    assert {e.audit_id for e in entries} == ids
    assert all(e.audit_id.startswith("ev-1-") for e in entries)


async def test_each_hotel_is_looked_up_once():
    executor = make_executor(hotel_tool=True)
    hotels = {"DLX-NRF": "EGE", "STD-FLEX": "EGE"}

    data, _, flags = await backfill(extraction("DLX-NRF", "STD-FLEX"), executor, hotels)

    assert [(h.args, h.status) for h in data.hotels] == [({"hotel_id": "EGE"}, "ok")]
    assert data.hotels[0].data["facilities"]
    assert flags == ()


async def test_a_company_without_the_hotel_tool_gets_no_hotel_lookup():
    ota = HttpCatalogData({"get_procedure": "https://ota.example/{call_type}"}, company_name="x")
    executor = ToolExecutor(ota, evaluation_id="e")

    data, _, flags = await backfill(extraction("DLX-NRF", call_type=None), executor, {"DLX-NRF": "EGE"})

    assert data.hotels == ()
    assert not any("hotel" in flag for flag in flags)


async def test_products_without_a_hotel_id_are_flagged():
    """An agency API on data version v1 does not send it."""
    data, _, flags = await backfill(extraction("DLX-NRF"), make_executor(hotel_tool=True), {})
    assert data.hotels == ()
    assert flags == ("get_hotel: skipped, hotel ID unknown",)
