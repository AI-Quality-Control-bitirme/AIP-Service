"""Provider-neutral LLM client used by the precheck and the specialist agents (SCRUM-59)."""

from app.llm.client import LLMClient
from app.llm.errors import (
    LLMError,
    LLMPermanentError,
    LLMRateLimitError,
    LLMRetriesExhaustedError,
    LLMTimeoutError,
    LLMTransientError,
)
from app.llm.provider import LLMProvider
from app.llm.types import (
    AssistantMessage,
    LLMRequest,
    LLMResponse,
    Message,
    ProviderOutput,
    ToolCall,
    ToolResultMessage,
    ToolSpec,
)

__all__ = [
    "AssistantMessage",
    "LLMClient",
    "LLMError",
    "LLMPermanentError",
    "LLMProvider",
    "LLMRateLimitError",
    "LLMRequest",
    "LLMResponse",
    "LLMRetriesExhaustedError",
    "LLMTimeoutError",
    "LLMTransientError",
    "Message",
    "ProviderOutput",
    "ToolCall",
    "ToolResultMessage",
    "ToolSpec",
]
