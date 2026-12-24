"""Gemini adapter: the only module that imports the google-genai SDK.

It makes one attempt and translates SDK types and errors into ours. Retries live in
LLMClient, so the SDK's own retry is switched off (attempts=1). Verified against
google-genai 3.6.1: with retry_options unset, the SDK still retries once on
connection errors when aiohttp is installed.
"""

import re
from typing import Any

import httpx2
from google import genai
from google.genai import errors, types

from app.llm.errors import (
    LLMError,
    LLMPermanentError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMTransientError,
)
from app.llm.types import AssistantMessage, LLMRequest, ProviderOutput, ToolCall, ToolResultMessage, ToolSpec

# HTTP status codes worth retrying: request timeout, rate limit, server-side failures.
TRANSIENT_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
# Connection failures and connections dropped mid-response (NetworkError covers
# ConnectError, ReadError, WriteError; RemoteProtocolError is "server disconnected").
NETWORK_ERRORS = (httpx2.NetworkError, httpx2.RemoteProtocolError)


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, model: str, timeout_s: float, *, client: Any | None = None) -> None:
        self.model = model
        self._client = client or genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=int(timeout_s * 1000),  # the SDK expects milliseconds
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    async def generate(self, request: LLMRequest) -> ProviderOutput:
        schema = request.json_schema
        config = types.GenerateContentConfig(
            system_instruction=request.system,
            response_mime_type="application/json" if schema is not None else None,
            response_json_schema=schema,
        )
        if request.tools:
            config.tools = [_to_tool(request.tools)]
            # LLMClient's caller runs the tools, so the SDK must not call them itself.
            config.automatic_function_calling = types.AutomaticFunctionCallingConfig(disable=True)
            mode = types.FunctionCallingConfigMode.AUTO if request.allow_tool_calls else types.FunctionCallingConfigMode.NONE
            config.tool_config = types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode=mode))
        try:
            response = await self._client.aio.models.generate_content(
                model=self.model, contents=_to_contents(request), config=config
            )
        except (errors.APIError, httpx2.TimeoutException, *NETWORK_ERRORS) as exc:
            raise _to_llm_error(exc) from exc

        return self._to_output(response)

    def _to_output(self, response: types.GenerateContentResponse) -> ProviderOutput:
        content = response.candidates[0].content if response.candidates else None
        parts = (content.parts or []) if content else []
        # Read parts, not response.text, so our code never triggers the SDK text warning. The SDK
        # itself may still log it once when response_json_schema is set and the response has
        # function_call parts (it fills `.parsed`); harmless, field names only.
        text = "".join(p.text for p in parts if p.text and not p.thought)
        tool_calls = tuple(
            ToolCall(id=p.function_call.id, name=p.function_call.name or "", args=dict(p.function_call.args or {}))
            for p in parts
            if p.function_call
        )
        if not text and not tool_calls:
            raise LLMPermanentError(f"Gemini returned no text (finish_reason={_finish_reason(response)})")

        usage = response.usage_metadata
        input_tokens = (usage.prompt_token_count or 0) if usage else 0
        # Thinking tokens are billed as output, so they count toward output usage (AC14).
        output_tokens = ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else 0
        return ProviderOutput(
            text=text,
            model=response.model_version or self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            tool_calls=tool_calls,
            provider_state=content,
        )


def _to_tool(tools: tuple[ToolSpec, ...]) -> types.Tool:
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=t.parameters)
            for t in tools
        ]
    )


def _to_contents(request: LLMRequest) -> str | list[types.Content]:
    """The prompt as a plain string, or as a conversation when there are messages."""
    if not request.messages:
        return request.prompt
    contents = [types.Content(role="user", parts=[types.Part.from_text(text=request.prompt)])]
    results: list[types.Part] = []  # consecutive tool results share one user turn
    for message in request.messages:
        if isinstance(message, ToolResultMessage):
            results.append(
                types.Part(
                    function_response=types.FunctionResponse(
                        id=message.call_id, name=message.name, response=message.response
                    )
                )
            )
            continue
        if results:
            contents.append(types.Content(role="user", parts=results))
            results = []
        contents.append(_to_model_content(message))
    if results:
        contents.append(types.Content(role="user", parts=results))
    return contents


def _to_model_content(message: AssistantMessage) -> types.Content:
    # The original Content keeps provider extras such as thought signatures.
    if isinstance(message.provider_state, types.Content):
        return message.provider_state
    parts = [types.Part.from_text(text=message.text)] if message.text else []
    parts += [
        types.Part(function_call=types.FunctionCall(id=c.id, name=c.name, args=c.args)) for c in message.tool_calls
    ]
    return types.Content(role="model", parts=parts)


def _to_llm_error(exc: Exception) -> LLMError:
    if isinstance(exc, httpx2.TimeoutException):
        return LLMTimeoutError(f"Gemini request timed out: {type(exc).__name__}")
    if isinstance(exc, NETWORK_ERRORS):
        return LLMTransientError(f"Gemini connection failed: {type(exc).__name__}")
    assert isinstance(exc, errors.APIError)
    message = f"Gemini {exc.code} {exc.status}: {exc.message}"
    if exc.code == 429:
        return LLMRateLimitError(message, retry_after_s=_retry_after_s(exc))
    if exc.code in TRANSIENT_STATUS_CODES:
        return LLMTransientError(message)
    return LLMPermanentError(message)


def _retry_after_s(exc: errors.APIError) -> float | None:
    """The delay from the RetryInfo detail ("52s"), or from the message when the detail is missing."""
    body = exc.details if isinstance(exc.details, dict) else {}
    error = body.get("error", body)
    details = error.get("details") if isinstance(error, dict) else None
    for detail in details if isinstance(details, list) else []:
        if isinstance(detail, dict) and str(detail.get("@type", "")).endswith("google.rpc.RetryInfo"):
            if match := re.fullmatch(r"(\d+(?:\.\d+)?)s", str(detail.get("retryDelay"))):
                return float(match[1])
    match = re.search(r"retry in (\d+(?:\.\d+)?)s", exc.message or "")
    return float(match[1]) if match else None


def _finish_reason(response: types.GenerateContentResponse) -> str | None:
    if not response.candidates or response.candidates[0].finish_reason is None:
        return None
    reason = response.candidates[0].finish_reason
    return getattr(reason, "value", str(reason))
