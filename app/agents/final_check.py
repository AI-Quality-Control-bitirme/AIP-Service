"""Final check: review specialist findings and revise a criterion when the call requires it."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from pathlib import Path

from app.agents.context import AgentContext
from app.agents.errors import AgentOutputError
from app.agents.precheck.schema import CustomerError
from app.agents.prompts import format_context, format_customer_errors, format_transcript
from app.agents.result import AgentResult, CriterionResult
from app.agents.rubric import Rubric
from app.agents.transcript import Transcript
from app.agents.validation import validate_output
from app.llm import LLMClient

logger = logging.getLogger("app.agents")

AGENT = "final_check"
PROMPT_FILE = Path(__file__).parent / "prompts" / "final_check.md"


def output_schema(agent_criteria: dict[str, tuple[str, ...]]) -> dict:
    """Shape only. Unknown agents and incomplete criteria are rejected after the answer."""
    return {
        "type": "object",
        "properties": {
            "agent": {"type": "string", "enum": [AGENT]},
            "agents": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "agent": {"type": "string", "enum": list(agent_criteria)},
                        "criteria": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "criterion_id": {"type": "string"},
                                    "score": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                                    "reason": {"type": "string"},
                                    "evidence_segment_ids": {"type": "array", "items": {"type": "string"}},
                                    "customer_error_only": {"type": "boolean"},
                                },
                                "required": [
                                    "criterion_id", "score", "reason", "evidence_segment_ids", "customer_error_only",
                                ],
                            },
                        },
                    },
                    "required": ["agent", "criteria"],
                },
            },
        },
        "required": ["agent", "agents"],
    }


class FinalCheckResult:
    def __init__(
        self,
        results: tuple[AgentResult, ...],
        *,
        raw_text: str,
        system_prompt: str,
        user_prompt: str,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        changed_agents: tuple[str, ...],
    ) -> None:
        self.results = results
        self.raw_text = raw_text
        self.system_prompt = system_prompt
        self.user_prompt = user_prompt
        self.provider = provider
        self.model = model
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.changed_agents = changed_agents


class FinalCheckAgent:
    def __init__(self, rubric: Rubric, llm: LLMClient, *, prompt_path: Path = PROMPT_FILE) -> None:
        self._rubric = rubric
        self._llm = llm
        self._template = prompt_path.read_text(encoding="utf-8").strip()
        digest = hashlib.sha256(self._template.encode("utf-8")).hexdigest()
        self.prompt_version = f"{AGENT}@{digest[:12]}"

    def build_system(self) -> str:
        return self._template

    def build_prompt(
        self,
        transcript: Transcript,
        results: Sequence[AgentResult],
        context: AgentContext | None = None,
        customer_errors: Sequence[CustomerError] = (),
    ) -> str:
        findings = [
            {
                "agent": result.agent,
                "criteria": [criterion.model_dump(mode="json") for criterion in result.criteria],
            }
            for result in results
        ]
        parts = []
        if context is not None:
            parts.append(format_context(context))
        parts.append("## Transcript\n" + format_transcript(transcript))
        if customer_errors:
            parts.append(format_customer_errors(customer_errors))
        parts.append("## Specialist findings\n" + json.dumps(findings, ensure_ascii=False, indent=2))
        return "\n\n".join(parts)

    async def review(
        self,
        transcript: Transcript,
        results: Sequence[AgentResult],
        context: AgentContext | None = None,
        customer_errors: Sequence[CustomerError] = (),
    ) -> FinalCheckResult:
        system = self.build_system()
        prompt = self.build_prompt(transcript, results, context, customer_errors)
        criteria_by_agent = {
            result.agent: self._rubric.agents[result.agent].criterion_ids for result in results
        }
        response = await self._llm.generate(
            system=system, prompt=prompt, json_schema=output_schema(criteria_by_agent),
        )
        try:
            revised = apply_revisions(response.text, results, self._rubric, transcript.segment_ids)
        except AgentOutputError as exc:
            logger.warning(
                "final check output rejected provider=%s model=%s reason=%s",
                response.provider, response.model, exc,
            )
            raise
        changed = tuple(
            result.agent for result, original in zip(revised, results, strict=True)
            if result.criteria != original.criteria
        )
        logger.info(
            "final check provider=%s model=%s changed=%d",
            response.provider, response.model, len(changed),
        )
        return FinalCheckResult(
            revised,
            raw_text=response.text,
            system_prompt=system,
            user_prompt=prompt,
            provider=response.provider,
            model=response.model,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            changed_agents=changed,
        )


def apply_revisions(
    text: str,
    results: Sequence[AgentResult],
    rubric: Rubric,
    segment_ids: set[str] | frozenset[str],
) -> tuple[AgentResult, ...]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AgentOutputError(f"malformed JSON: {exc}") from None
    if not isinstance(data, dict):
        raise AgentOutputError("top level must be an object")
    if data.get("agent") != AGENT:
        raise AgentOutputError(f"agent does not match {AGENT!r}")
    agents = data.get("agents")
    if not isinstance(agents, list):
        raise AgentOutputError("agents must be a list")

    known = {result.agent: result for result in results}
    seen: set[str] = set()
    updates: dict[str, tuple[CriterionResult, ...]] = {}
    for index, item in enumerate(agents):
        if not isinstance(item, dict) or not isinstance(item.get("agent"), str):
            raise AgentOutputError(f"agents[{index}] must be an object with a string agent")
        name = item["agent"]
        if name not in known:
            raise AgentOutputError(f"unknown agent {name!r}")
        if name in seen:
            raise AgentOutputError(f"duplicate result for agent {name!r}")
        seen.add(name)
        updates[name] = validate_output(
            json.dumps({"agent": name, "criteria": item.get("criteria")}),
            name,
            rubric.agents[name].criterion_ids,
            segment_ids,
        )

    revised = []
    for result in results:
        criteria = updates.get(result.agent)
        revised.append(result if criteria is None else result.model_copy(update={"criteria": criteria}))
    return tuple(revised)
