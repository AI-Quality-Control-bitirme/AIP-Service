"""Real Gemini call for the product knowledge agent (SCRUM-84). Run only with `pytest -m integration`.

The context is built straight from the sample OTA data for T01's products and stay, so
this test makes one LLM request and no precheck call. T01 has a placed PK1 error (weekend
price); the score is printed, not asserted, because LLM output varies.
"""

from datetime import date
from pathlib import Path

import pytest

from app.agents import AgentContext, Transcript
from app.agents.precheck import CompanyData, Lookup
from app.agents.precheck.schema import ProductMatch, Stay
from app.config import Settings
from app.llm import LLMClient
from app.llm.providers.gemini import GeminiProvider
from app.tools.ota_data import load_fixture
from tests.support import load_agent

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SAMPLE = Path(__file__).parents[1] / "fixtures" / "transcripts" / "T01.json"
ARRIVAL, DEPARTURE = date(2026, 11, 14), date(2026, 11, 16)
PRODUCTS = ("DLX-FLEX", "DLX-NRF")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
def api_key(settings: Settings) -> str:
    if settings.gemini_api_key is None:
        pytest.skip("GEMINI_API_KEY is not set")
    return settings.gemini_api_key.get_secret_value()


def ok(tool: str, args: dict, data: dict) -> Lookup:
    return Lookup(tool=tool, args=args, status="ok", data=data, error=None, audit_id=None)


async def t01_context() -> AgentContext:
    ota = load_fixture()
    products, availability = [], []
    for product_id in PRODUCTS:
        products.append(ok("get_product", {"product_id": product_id}, await ota.get_product(product_id)))
        args = {"product_id": product_id, "arrival_date": ARRIVAL.isoformat(), "departure_date": DEPARTURE.isoformat()}
        availability.append(ok("get_availability", args, await ota.get_availability(product_id, ARRIVAL, DEPARTURE)))
    return AgentContext(
        call_type="booking",
        products=(
            ProductMatch(mention="esnek fiyat", product_id="DLX-FLEX", evidence_segment_ids=("S3",)),
            ProductMatch(mention="iadesiz", product_id="DLX-NRF", evidence_segment_ids=("S4",)),
        ),
        stay=Stay(arrival_date=ARRIVAL, departure_date=DEPARTURE),
        company_data=CompanyData(products=tuple(products), availability=tuple(availability), procedure=None),
        extra_lookups=(),
    )


async def test_product_knowledge_agent_evaluates_t01_with_company_data(settings, api_key):
    transcript = Transcript.model_validate_json(SAMPLE.read_text(encoding="utf-8"))
    provider = GeminiProvider(api_key=api_key, model=settings.llm_model, timeout_s=settings.llm_timeout_s)
    agent = load_agent("product_knowledge", LLMClient(provider, timeout_s=settings.llm_timeout_s))

    result = await agent.evaluate(transcript, await t01_context())

    print(f"\nT01 product knowledge: {[(c.criterion_id, c.score) for c in result.criteria]}")
    assert [c.criterion_id for c in result.criteria] == ["PK1", "PK2"]
    assert not result.flagged, [(c.criterion_id, c.issues) for c in result.criteria if c.flagged]
    assert result.provider == "gemini" and result.model
    assert result.input_tokens > 0
