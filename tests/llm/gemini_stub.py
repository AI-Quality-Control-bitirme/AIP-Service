"""Shared stubs for the Gemini adapter tests: the SDK client is replaced, so no network call is made."""

from types import SimpleNamespace

from google.genai import types

from app.llm.providers.gemini import GeminiProvider

MODEL = "gemini-3.5-flash-lite"


class StubModels:
    """Replaces client.aio.models; records the call and returns or raises a preset."""

    def __init__(self, result) -> None:
        self.result = result
        self.kwargs: dict = {}

    async def generate_content(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


def make_provider(result) -> tuple[GeminiProvider, StubModels]:
    stub = StubModels(result)
    client = SimpleNamespace(aio=SimpleNamespace(models=stub))
    return GeminiProvider(api_key="test-key", model=MODEL, timeout_s=30, client=client), stub


def gemini_response(
    text: str | None = "ok",
    *,
    finish_reason: str = "STOP",
    model_version: str | None = None,
    usage: types.GenerateContentResponseUsageMetadata | None = None,
) -> types.GenerateContentResponse:
    parts = [types.Part(text=text)] if text is not None else []
    candidate = types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=finish_reason)
    return types.GenerateContentResponse(candidates=[candidate], model_version=model_version, usage_metadata=usage)
