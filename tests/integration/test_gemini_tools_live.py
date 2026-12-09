"""Real Gemini tool calling. Run only with `pytest -m integration`.

Checks what the unit tests cannot: a real tool round followed by a continuation request
(thought-signature replay) works, and whether Gemini accepts a JSON schema together with
tool declarations. Each test makes two or three short calls.
"""

import json

import pytest

from app.agents.tool_loop import run_tool_loop
from app.config import Settings
from app.llm import LLMClient
from app.llm.providers.gemini import GeminiProvider
from app.tools.executor import ToolExecutor
from app.tools.hotel_data import load_fixture

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SYSTEM = "You may call the provided tools. When you have the data, answer with JSON only."
PROMPT = 'Use get_product to look up DLX-NRF, then answer with its weekend price as JSON {"price": int}'
SCHEMA = {"type": "object", "properties": {"price": {"type": "integer"}}, "required": ["price"]}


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


async def _run(settings: Settings, api_key: str, *, schema_in_tool_rounds: bool):
    provider = GeminiProvider(api_key=api_key, model=settings.llm_model, timeout_s=settings.llm_timeout_s)
    llm = LLMClient(provider, timeout_s=settings.llm_timeout_s, max_retries=settings.llm_max_retries)
    executor = ToolExecutor(load_fixture(), evaluation_id="smoke-1")
    return await run_tool_loop(
        llm,
        executor,
        caller="smoke",
        system=SYSTEM,
        prompt=PROMPT,
        json_schema=SCHEMA,
        schema_in_tool_rounds=schema_in_tool_rounds,
    )


def _assert_tool_called(result) -> None:
    assert any(r.tool == "get_product" and r.ok for r in result.records)


async def test_tool_round_and_continuation(settings, api_key):
    result = await _run(settings, api_key, schema_in_tool_rounds=False)

    _assert_tool_called(result)
    # Without a schema in tool rounds the answer may be fenced text; strict JSON is the next test's job.
    assert "3230" in result.text


async def test_schema_with_tools_combination(settings, api_key):
    # If Gemini rejects schema + tools, the provider's error is left visible on purpose.
    result = await _run(settings, api_key, schema_in_tool_rounds=True)

    _assert_tool_called(result)
    assert json.loads(result.text)["price"] == 3230
