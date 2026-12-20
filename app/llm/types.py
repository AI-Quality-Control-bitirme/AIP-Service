"""Provider-neutral request and response types of the LLM client.

The tool types only carry messages: the LLM layer never runs a tool.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolSpec(BaseModel):
    """A tool the LLM may ask for: name, description and a JSON-schema-like parameters dict."""

    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    parameters: dict[str, Any]


class ToolCall(BaseModel):
    """One tool call the LLM asked for. `args` is unchecked: the executor validates it."""

    model_config = ConfigDict(frozen=True)

    id: str | None = None
    name: str
    args: Any


class AssistantMessage(BaseModel):
    """An earlier LLM turn, sent back in the conversation. `provider_state` is opaque and
    only read by the adapter that produced it (for example to replay provider-specific parts)."""

    model_config = ConfigDict(frozen=True)

    role: Literal["assistant"] = "assistant"
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    provider_state: Any = None


class ToolResultMessage(BaseModel):
    """The result of one tool call, answering the call with the same `call_id` (or name)."""

    model_config = ConfigDict(frozen=True)

    role: Literal["tool"] = "tool"
    call_id: str | None
    name: str
    response: dict[str, Any]


Message = AssistantMessage | ToolResultMessage


class LLMRequest(BaseModel):
    """One prompt sent to a provider. `json_schema` asks for structured (JSON) output.

    The conversation is the user `prompt` followed by `messages`.
    """

    model_config = ConfigDict(frozen=True)

    system: str
    prompt: str
    json_schema: dict[str, Any] | None = None
    messages: tuple[Message, ...] = ()
    tools: tuple[ToolSpec, ...] = ()
    allow_tool_calls: bool = True


class ProviderOutput(BaseModel):
    """What a provider returns for one successful attempt."""

    model_config = ConfigDict(frozen=True)

    text: str = ""
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    tool_calls: tuple[ToolCall, ...] = ()
    provider_state: Any = None


class LLMResponse(BaseModel):
    """What the client returns to an agent: the text plus usage for logging and versioning (UC08, AC14)."""

    model_config = ConfigDict(frozen=True)

    text: str
    provider: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    latency_s: float = Field(ge=0)
    retries: int = Field(ge=0)
    tool_calls: tuple[ToolCall, ...] = ()
    provider_state: Any = None

    def as_message(self) -> AssistantMessage:
        """This response as a conversation message, to send back with the tool results."""
        return AssistantMessage(text=self.text, tool_calls=self.tool_calls, provider_state=self.provider_state)
