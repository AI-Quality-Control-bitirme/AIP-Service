"""Agent errors. Messages never contain transcript text, reasons or raw LLM output."""


class AgentError(Exception):
    """Base class for agent errors."""


class AgentConfigError(AgentError):
    """The rubric or a prompt file does not fit the requested agent."""


class AgentOutputError(AgentError):
    """The LLM answer is structurally invalid, so no result is produced (AC07)."""


class PrecheckOutputError(AgentOutputError):
    """The precheck LLM answer is structurally invalid (AC07)."""
