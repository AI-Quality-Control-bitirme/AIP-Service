"""Real Gemini call for the communication agent. Run only with `pytest -m integration`.

Checks what the unit tests cannot: Gemini accepts the agent's output schema (including
`anyOf` for a nullable score) and a real answer on a sample transcript passes validation.
One call on a short synthetic transcript; a few thousand tokens.
"""

from pathlib import Path

import pytest

from app.agents import Transcript
from app.config import Settings
from app.llm import LLMClient
from app.llm.providers.gemini import GeminiProvider
from tests.support import load_agent

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SAMPLE = Path(__file__).parents[1] / "fixtures" / "transcripts" / "T01.json"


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


async def test_communication_agent_evaluates_sample_transcript(settings, api_key):
    transcript = Transcript.model_validate_json(SAMPLE.read_text(encoding="utf-8"))
    provider = GeminiProvider(api_key=api_key, model=settings.llm_model, timeout_s=settings.llm_timeout_s)
    agent = load_agent("communication", LLMClient(provider, timeout_s=settings.llm_timeout_s))

    result = await agent.evaluate(transcript)

    assert [c.criterion_id for c in result.criteria] == ["COM1", "COM2", "COM3"]
    assert not result.flagged, [(c.criterion_id, c.issues) for c in result.criteria if c.flagged]
    assert result.provider == "gemini" and result.model
    assert result.input_tokens > 0
