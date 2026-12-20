"""Shared agent-selection keys.

Imported from precheck so there is one AgentRules implementation.
`app.agents` must not import `app.companies` or `app.evaluation`. The composition
root resolves the company and passes `profile.rules` into `build_precheck`.
"""

from app.agents.precheck.rules import AGENT_KEYS, CALL_TYPES, AgentRules

__all__ = ["AGENT_KEYS", "CALL_TYPES", "AgentRules"]
