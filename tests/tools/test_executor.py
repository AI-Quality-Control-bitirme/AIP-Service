import logging
import pytest

from app.tools.executor import ToolExecutor
from app.tools.catalog import HttpCatalogData, CatalogData

pytestmark = pytest.mark.anyio


class SpyOta:
    """Delegates to the fixture and records which methods were called."""

    def __init__(self, inner):
        self._inner = inner
        self.calls: list[str] = []
        self.company_name = inner.company_name
        self.catalog_version = inner.catalog_version

    @property
    def tools(self):
        return self._inner.tools

    async def list_products(self):
        self.calls.append("list_products")
        return await self._inner.list_products()

    async def get_product(self, product_id):
        self.calls.append("get_product")
        return await self._inner.get_product(product_id)

    async def get_availability(self, product_id, arrival, departure):
        self.calls.append("get_availability")
        return await self._inner.get_availability(product_id, arrival, departure)

    async def get_hotel(self, hotel_id):
        self.calls.append("get_hotel")
        return await self._inner.get_hotel(hotel_id)

    async def get_procedure(self, call_type):
        self.calls.append("get_procedure")
        return await self._inner.get_procedure(call_type)


@pytest.fixture
def spy(ota) -> SpyOta:
    return SpyOta(ota)


@pytest.fixture
def executor(spy) -> ToolExecutor:
    return ToolExecutor(spy, evaluation_id="ev1")


async def test_valid_call_runs_and_records(executor):
    record = await executor.execute("get_product", {"product_id": "DLX-NRF"}, "precheck")

    assert record.ok
    assert record.data["product_id"] == "DLX-NRF"
    assert record.audit_id == "ev1-1"
    assert record.caller == "precheck"
    assert record.args == {"product_id": "DLX-NRF"}
    assert executor.records == (record,)
    assert record.to_llm_response() == {"ok": True, "data": record.data}


async def test_availability_dispatch_passes_dates(executor):
    args = {"product_id": "DLX-NRF", "arrival_date": "2026-11-14", "departure_date": "2026-11-16"}

    record = await executor.execute("get_availability", args, "precheck")

    assert record.ok
    assert record.args == args  # dates stay strings
    assert len(record.data["nights"]) == 2


async def test_unknown_tool_not_dispatched(executor, spy):
    record = await executor.execute("book_room", {"x": "S3 text"}, "precheck")

    assert spy.calls == []
    assert not record.ok
    assert record.error_code == "unknown_tool"
    assert record.tool == "<unknown>"
    assert record.args == {"<unknown>": "<redacted>"}  # a tool we do not know has no known arg names
    assert record.to_llm_response() == {"ok": False, "error": record.error}


@pytest.mark.parametrize("args", [None, [], "DLX", {"product_id": ""}])
async def test_invalid_args_not_dispatched(executor, spy, args):
    record = await executor.execute("get_product", args, "precheck")

    assert spy.calls == []
    assert record.error_code == "invalid_args"
    assert record.tool == "get_product"
    assert "DLX" not in record.error
    assert record.args in ({}, {"product_id": "<redacted>"})


async def test_invalid_args_error_has_no_input_value(executor):
    record = await executor.execute(
        "get_availability",
        {"product_id": "P", "arrival_date": "2026-13-45", "departure_date": "2026-13-46"},
        "precheck",
    )

    assert record.error_code == "invalid_args"
    assert "2026-13" not in record.error


async def test_tool_error_recorded(executor):
    record = await executor.execute("get_product", {"product_id": "NOPE-1"}, "precheck")

    assert record.ok is False
    assert record.error_code == "tool_error"
    assert "NOPE-1" in record.error
    assert record.args == {"product_id": "NOPE-1"}


async def test_other_exceptions_propagate(spy):
    async def boom(product_id):
        raise RuntimeError("bug")

    spy.get_product = boom
    executor = ToolExecutor(spy, evaluation_id="ev1")

    with pytest.raises(RuntimeError):
        await executor.execute("get_product", {"product_id": "DLX-NRF"}, "precheck")


async def test_other_exceptions_recorded_before_propagating(spy, caplog):
    async def boom(product_id):
        raise RuntimeError("detail from the adapter")

    spy.get_product = boom
    executor = ToolExecutor(spy, evaluation_id="ev1")

    with caplog.at_level(logging.INFO, logger="app.tools"), pytest.raises(RuntimeError):
        await executor.execute("get_product", {"product_id": "DLX-NRF"}, "precheck")

    (record,) = executor.records
    assert (record.ok, record.error_code, record.error) == (False, "internal_error", "RuntimeError")
    assert "audit_id=ev1-1" in caplog.text
    assert "detail from the adapter" not in caplog.text


async def test_tool_error_log_has_no_arg_values(executor, caplog):
    # A digits-only value fits the product_id pattern but is not in the catalog (e.g. a phone number).
    with caplog.at_level(logging.INFO, logger="app.tools"):
        record = await executor.execute("get_product", {"product_id": "05321234567"}, "precheck")

    assert record.error_code == "tool_error"
    assert "error_code=tool_error" in caplog.text
    assert "05321234567" not in caplog.text


async def test_reject_over_cap(executor, spy):
    record = executor.reject(
        "get_product", {"product_id": "S3 text"}, "precheck", "over_round_cap", "Too many calls."
    )

    assert spy.calls == []
    assert executor.records == (record,)
    assert record.tool == "get_product"
    assert record.error_code == "over_round_cap"
    assert record.error == "Too many calls."
    assert record.args == {"product_id": "<redacted>"}


async def test_reject_unknown_name_uses_placeholder(executor):
    record = executor.reject("evil", {}, "precheck", "unknown_tool", "Not allowed.")

    assert record.tool == "<unknown>"


async def test_log_line_has_ids_no_redacted_values(executor, caplog):
    with caplog.at_level(logging.INFO, logger="app.tools"):
        await executor.execute("book_room", {"x": "S3 text"}, "precheck")
        executor.reject("get_product", {"product_id": "S3 text"}, "precheck", "over_round_cap", "Cap.")

    assert "evaluation_id=ev1" in caplog.text
    assert "audit_id=" in caplog.text
    assert "S3 text" not in caplog.text


async def test_log_line_valid_call_has_args_and_result(executor, caplog):
    with caplog.at_level(logging.INFO, logger="app.tools"):
        await executor.execute("get_product", {"product_id": "DLX-NRF"}, "precheck")

    assert "args=" in caplog.text and "result=" in caplog.text


async def test_correlation_id_carried(spy, caplog):
    executor = ToolExecutor(spy, evaluation_id="ev1", correlation_id="corr-9")

    with caplog.at_level(logging.INFO, logger="app.tools"):
        record = await executor.execute("get_procedure", {"call_type": "booking"}, "precheck")

    assert record.correlation_id == "corr-9"
    assert "correlation_id=corr-9" in caplog.text


async def test_clock_is_injected(spy):
    ticks = iter([1.0, 1.25])
    executor = ToolExecutor(spy, evaluation_id="ev1", clock=lambda: next(ticks))

    record = await executor.execute("get_procedure", {"call_type": "booking"}, "precheck")

    assert record.duration_ms == pytest.approx(250.0)


def test_spy_satisfies_protocol(spy):
    assert isinstance(spy, CatalogData)


async def test_transcript_like_product_id_is_invalid_args_and_not_logged(executor, spy, caplog):
    text = "Musteri Ayse Yilmaz 0532 111 22 33"
    with caplog.at_level(logging.DEBUG, logger="app"):
        record = await executor.execute("get_product", {"product_id": text}, "precheck")

    assert spy.calls == []
    assert record.error_code == "invalid_args"
    assert record.args == {"product_id": "<redacted>"}
    assert all("Ayse" not in r.getMessage() and "0532" not in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("name", ["get_product", "book_room"])
async def test_unknown_arg_name_is_not_recorded_or_logged(executor, spy, caplog, name):
    # An argument name the tool does not define may be transcript text the LLM produced (AC15).
    text = "Ayse Yilmaz 0532 111 22 33"
    with caplog.at_level(logging.DEBUG, logger="app"):
        record = await executor.execute(name, {"product_id": "DLX-NRF", text: 1}, "precheck")

    assert spy.calls == []
    assert "Ayse" not in record.model_dump_json()
    assert all("Ayse" not in r.getMessage() for r in caplog.records)
    assert record.args["<unknown>"] == "<redacted>"


async def test_reject_keeps_only_known_arg_names(executor):
    record = executor.reject(
        "get_product", {"product_id": "x", "Ayse Yilmaz": "y"}, "precheck", "over_round_cap", "Cap."
    )

    assert record.args == {"product_id": "<redacted>", "<unknown>": "<redacted>"}


def test_only_the_tools_with_an_address_are_offered():
    ota = HttpCatalogData({"get_procedure": "https://ota.example/steps/{call_type}"}, company_name="Rezona")
    assert [spec["name"] for spec in ToolExecutor(ota, evaluation_id="e").tool_specs()] == ["get_procedure"]


async def test_get_hotel_returns_the_facilities(executor):
    record = await executor.execute("get_hotel", {"hotel_id": "EGE"}, "precheck")
    assert record.ok
    assert record.data["hotel_name"] == "Ege Mavi Otel" and record.data["facilities"]


@pytest.mark.parametrize("args", [{}, {"hotel_id": ""}, {"hotel_id": "Ege Mavi Otel"}, {"hotel_id": "../admin"}, {"hotel_id": "EGE", "x": 1}])
async def test_get_hotel_with_missing_or_invalid_arguments_is_not_dispatched(executor, spy, args):
    record = await executor.execute("get_hotel", args, "precheck")
    assert record.error_code == "invalid_args"
    assert spy.calls == []


async def test_an_unknown_hotel_is_a_tool_error(executor):
    assert (await executor.execute("get_hotel", {"hotel_id": "NOPE"}, "precheck")).error_code == "tool_error"
