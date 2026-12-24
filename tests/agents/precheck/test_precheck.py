import json
import logging
from datetime import date
from pathlib import Path

import pytest

from app.agents.errors import AgentConfigError, PrecheckOutputError
from app.agents.precheck import Precheck, PrecheckResult
from app.config import Settings
from app.llm.client import LLMClient
from app.llm.errors import LLMPermanentError
from app.llm.providers.fake import FakeProvider
from app.llm.types import ProviderOutput, ToolCall
from app.tools.catalog import load_fixture
from tests.support import profile

pytestmark = pytest.mark.anyio

CALL_DATE = date(2026, 11, 3)


def answer(**override) -> str:
    data = {
        "call_type": "booking",
        "call_type_evidence_segment_ids": ["S2"],
        "products": [
            {"mention": "esnek fiyat", "product_id": "DLX-FLEX", "evidence_segment_ids": ["S3"]},
            {"mention": "iadesiz fiyat", "product_id": "DLX-NRF", "evidence_segment_ids": ["S3", "S4"]},
        ],
        "stay": {"arrival_date": "2026-11-14", "departure_date": "2026-11-16"},
    }
    data.update(override)
    return json.dumps(data)


def calls(*calls: ToolCall) -> ProviderOutput:
    return ProviderOutput(model="fake-model", input_tokens=10, output_tokens=5, tool_calls=tuple(calls))


def make(responses, **kwargs):
    provider = FakeProvider(responses)
    llm = LLMClient(provider, timeout_s=5, max_retries=0)
    return provider, Precheck(llm, load_fixture(), profile().rules, **kwargs)


async def run(precheck, transcript, **kwargs):
    kwargs.setdefault("call_date", CALL_DATE)
    return await precheck.run(transcript, **kwargs)


async def test_valid_output(transcript):
    _, precheck = make([answer()])
    result = await run(precheck, transcript, correlation_id="corr-1")

    assert isinstance(result, PrecheckResult)
    assert result.call_type == "booking"
    assert result.call_type_evidence_segment_ids == ("S2",)
    assert [p.product_id for p in result.products] == ["DLX-FLEX", "DLX-NRF"]
    assert result.stay.arrival_date == date(2026, 11, 14)
    assert result.selected_agents == profile().rules.select_agents("booking")
    assert result.flags == ()
    assert result.correlation_id == "corr-1"
    assert len(result.evaluation_id) == 32
    assert result.catalog_version == load_fixture().catalog_version
    assert result.rules_version == profile().rules.rules_version
    assert result.prompt_version.startswith("precheck@") and len(result.prompt_version) == len("precheck@") + 12
    assert (result.provider, result.model) == ("fake", "fake-model")
    assert result.rounds == 1
    assert result.raw_text == answer()
    # No LLM tool calls: every record is a backfill record, all with this run's IDs.
    assert {r.caller for r in result.tool_calls} == {"precheck:backfill"}
    assert all(r.evaluation_id == result.evaluation_id and r.correlation_id == "corr-1" for r in result.tool_calls)
    assert [p.status for p in result.company_data.products] == ["ok", "ok"]
    assert result.company_data.procedure.status == "ok"


async def test_uploaded_product_details_reach_the_precheck_prompt(transcript):
    provider, precheck = make([answer()])
    await run(precheck, transcript, product_id="DLX-FLEX")

    system = provider.requests[0].system
    assert "Uploaded product_id: DLX-FLEX" in system
    assert "hotel_name: Ege Mavi Otel" in system
    assert "region: Ege" in system
    assert "room_name:" in system


async def test_uploaded_product_id_is_looked_up_even_if_the_llm_misses_it(transcript):
    missed = answer(products=[{"mention": "superior", "product_id": None, "evidence_segment_ids": ["S3"]}])
    _, precheck = make([missed])
    result = await run(precheck, transcript, product_id="DLX-FLEX")

    assert [p.product_id for p in result.products][0] == "DLX-FLEX"
    assert result.company_data.products[0].args == {"product_id": "DLX-FLEX"}
    assert result.company_data.products[0].status == "ok"


async def test_schema_and_tool_options_sent_to_llm(transcript):
    provider, precheck = make([answer()], max_tool_rounds=2)
    await run(precheck, transcript)

    request = provider.requests[0]
    assert request.json_schema is not None
    enum = request.json_schema["properties"]["products"]["items"]["properties"]["product_id"]["anyOf"][0]["enum"]
    assert "DLX-NRF" in enum
    assert {t.name for t in request.tools} == {"get_product", "get_availability", "get_hotel", "get_procedure"}
    assert request.prompt.startswith("[S1] (representative)")


async def test_invalid_json_rejected(transcript):
    _, precheck = make(["not json at all"])
    with pytest.raises(PrecheckOutputError):
        await run(precheck, transcript)


async def test_rejected_answer_carries_usage(transcript):
    _, precheck = make(["not json at all"])
    with pytest.raises(PrecheckOutputError) as info:
        await run(precheck, transcript)

    assert info.value.usage is not None
    assert info.value.usage.requests == 1


async def test_empty_final_text_rejected(transcript):
    _, precheck = make([""])
    with pytest.raises(PrecheckOutputError):
        await run(precheck, transcript)


async def test_llm_error_propagates(transcript):
    _, precheck = make([LLMPermanentError("boom")])
    with pytest.raises(LLMPermanentError):
        await run(precheck, transcript)


async def test_unknown_call_type(transcript):
    _, precheck = make([answer(call_type="refund")])
    result = await run(precheck, transcript)

    assert result.call_type is None
    assert result.selected_agents == ()
    assert result.flags.count("call_type: unknown value") == 1
    assert result.company_data.procedure is None


async def test_null_call_type_flagged_once(transcript):
    _, precheck = make([answer(call_type=None)])
    result = await run(precheck, transcript)

    assert result.selected_agents == ()
    assert [f for f in result.flags if f.startswith("call_type")] == ["call_type: not identified"]


async def test_unknown_product_id(transcript):
    products = [{"mention": "suit", "product_id": "NOPE", "evidence_segment_ids": ["S3"]}]
    _, precheck = make([answer(products=products)])
    result = await run(precheck, transcript)

    assert result.products[0].product_id is None
    assert "products[0].product_id: unknown id" in result.flags
    assert not any("NOPE" in f for f in result.flags)
    assert result.company_data.products == ()


async def test_failed_tool_call(transcript):
    ask = calls(ToolCall(id="c1", name="get_product", args={"product_id": "XXX"}))
    _, precheck = make([ask, answer()])
    result = await run(precheck, transcript)

    first = result.tool_calls[0]
    assert (first.caller, first.ok, first.error_code) == ("precheck", False, "tool_error")
    assert result.rounds == 2
    assert result.call_type == "booking"
    # Failed LLM lookups are neither company data nor extra lookups.
    assert result.extra_lookups == ()
    assert [p.status for p in result.company_data.products] == ["ok", "ok"]


async def test_llm_lookups_reused_and_extra_reported(transcript):
    ask = calls(
        ToolCall(id="c1", name="get_product", args={"product_id": "DLX-NRF"}),
        ToolCall(
            id="c2",
            name="get_availability",
            args={"product_id": "DLX-NRF", "arrival_date": "2026-11-14", "departure_date": "2026-11-15"},
        ),
    )
    _, precheck = make([ask, answer()])
    result = await run(precheck, transcript)

    callers = [(r.tool, r.caller) for r in result.tool_calls]
    assert callers[:2] == [("get_product", "precheck"), ("get_availability", "precheck")]
    assert callers.count(("get_product", "precheck:backfill")) == 1  # only DLX-FLEX
    assert [e.args["departure_date"] for e in result.extra_lookups] == ["2026-11-15"]
    assert result.company_data.products[1].audit_id == result.tool_calls[0].audit_id
    assert result.usage.requests == 2
    assert result.usage.input_tokens == 10


async def test_dates_unknown_skips_availability(transcript):
    stay = {"arrival_date": None, "departure_date": None}
    _, precheck = make([answer(stay=stay)])
    result = await run(precheck, transcript)

    assert [a.status for a in result.company_data.availability] == ["skipped", "skipped"]
    assert len([f for f in result.flags if f.startswith("availability")]) == 1


async def test_max_tool_rounds_zero(transcript):
    provider, precheck = make([answer()], max_tool_rounds=0)
    result = await run(precheck, transcript)

    assert provider.requests[0].tools == ()
    assert result.rounds == 1
    assert [p.status for p in result.company_data.products] == ["ok", "ok"]
    assert result.company_data.procedure.status == "ok"


async def test_prompt_has_no_unfilled_placeholders(transcript):
    provider, precheck = make([answer(), answer()])
    await run(precheck, transcript)
    await run(precheck, transcript, call_date=None)

    first, second = (r.system for r in provider.requests)
    assert "{{" not in first and "{{" not in second
    assert "Ege Mavi Otel" in first
    assert "- DLX-NRF: Ege Mavi Otel, Deluxe Deniz Manzaralı Oda, İadesiz Fiyat" in first
    assert "2026-11-03" in first
    assert f"Call date: {date.today().isoformat()}" in second
    assert "Call date: unknown" not in second


async def test_unknown_placeholder_in_template_rejected(transcript, tmp_path: Path):
    path = tmp_path / "precheck.md"
    path.write_text("{{COMPANY}} {{PRODUCT_INDEX}} {{CALL_DATE}} {{OTHER}}", encoding="utf-8")
    _, precheck = make([answer()], prompt_path=path)
    with pytest.raises(AgentConfigError):
        await run(precheck, transcript)


async def test_prompt_version_follows_template(tmp_path: Path):
    a, b = tmp_path / "a.md", tmp_path / "b.md"
    a.write_text("one {{COMPANY}} {{PRODUCT_INDEX}} {{CALL_DATE}}", encoding="utf-8")
    b.write_text("two {{COMPANY}} {{PRODUCT_INDEX}} {{CALL_DATE}}", encoding="utf-8")
    assert make([], prompt_path=a)[1].prompt_version != make([], prompt_path=b)[1].prompt_version


async def test_transcript_text_not_logged(transcript, caplog):
    secret = "Zebrasanatcisi"
    distinct = transcript.model_copy(
        update={"segments": (transcript.segments[0].model_copy(update={"text": f"Merhaba {secret}"}),
                             *transcript.segments[1:])}
    )
    ask = calls(ToolCall(id="c1", name="get_product", args={"product_id": "XXX"}))
    mention = "Gizlimention"
    products = [{"mention": mention, "product_id": "DLX-NRF", "evidence_segment_ids": ["S1"]}]
    _, precheck = make([ask, answer(products=products)])
    with caplog.at_level(logging.DEBUG):
        result = await run(precheck, distinct)

    records = [r for r in caplog.records if r.name == "app" or r.name.startswith("app.")]
    assert any(r.name == "app.agents" for r in records)
    for record in records:
        text = record.getMessage()
        assert secret not in text and mention not in text and result.raw_text not in text


async def test_run_logs_one_summary_line(transcript, caplog):
    _, precheck = make([answer()])
    with caplog.at_level(logging.INFO, logger="app.agents"):
        result = await run(precheck, transcript, correlation_id="corr-9")

    lines = [r.getMessage() for r in caplog.records if r.name == "app.agents"]
    assert len(lines) == 1
    assert f"evaluation_id={result.evaluation_id}" in lines[0]
    assert "correlation_id=corr-9" in lines[0]
    assert "call_type=booking" in lines[0]


async def test_ivr_only_needs_review_without_specialists(transcript, monkeypatch):
    from app.evaluation import run as pipeline

    monkeypatch.setattr(pipeline, "HttpCatalogData", lambda *args, **kwargs: load_fixture())
    reply = answer(ivr_segment_ids=sorted(transcript.segment_ids), products=[], call_type=None)
    result = await pipeline.evaluate_call(
        call_id=transcript.call_id, profile=profile(), transcript=transcript,
        llm=LLMClient(FakeProvider([reply]), timeout_s=5, max_retries=0), settings=Settings(),
    )
    assert result["review_required"] and result["overall_score"] is None
    assert result["review_reasons"] == [{"code": "only_announcements"}]
    assert result["agents"] == []
    assert set(result["ivr_segment_ids"]) == transcript.segment_ids
