"""One generic specialist agent, configured by data (SCRUM-60, approach A).

An agent is its key, its rubric section and its prompt file; the communication agent
is `load_agent("communication", llm)`. The steps are separate methods, so an agent that
later needs its own code logic can subclass this class and override one step.
"""

import logging
from pathlib import Path

from app.agents.context import AgentContext
from app.agents.errors import AgentConfigError, AgentOutputError
from app.agents.prompts import (
    PROMPTS_DIR,
    PromptTemplate,
    format_context,
    format_transcript,
    load_prompt,
    render_system,
)
from app.agents.result import AgentResult, CriterionResult
from app.agents.rubric import Rubric, load_rubric
from app.agents.transcript import Transcript
from app.agents.validation import output_schema, validate_output
from app.llm import LLMClient

logger = logging.getLogger("app.agents")

NO_COMPANY_DATA_REASON = "Şirket verisi alınamadı; değerlendirilemedi."


_PRODUCT_TOOLS = frozenset({"get_product", "get_availability"})


def _has_usable_company_data(context: AgentContext) -> bool:
    """At least one product or availability lookup succeeded, including the extra lookups:
    their data may still be checkable, and the prompt decides which dates and product it fits."""
    lookups = (*context.company_data.products, *context.company_data.availability, *context.extra_lookups)
    return any(lookup.status == "ok" and lookup.tool in _PRODUCT_TOOLS for lookup in lookups)


class SpecialistAgent:
    def __init__(self, agent: str, rubric: Rubric, prompt: PromptTemplate, llm: LLMClient) -> None:
        if agent not in rubric.agents:
            raise AgentConfigError(f"rubric has no agent {agent!r}")
        self._agent = agent
        self._rubric = rubric
        self._criteria = rubric.agents[agent]
        self._prompt = prompt
        self._llm = llm

    @property
    def agent(self) -> str:
        return self._agent

    def build_system(self) -> str:
        return render_system(self._prompt, self._criteria)

    def build_prompt(self, transcript: Transcript, context: AgentContext | None = None) -> str:
        """The user prompt: the transcript, after the company data section when a context is given.
        The context never goes into the system prompt, so the prompt version does not depend on it."""
        if context is None:
            return format_transcript(transcript)
        return format_context(context) + "\n\n## Transcript\n" + format_transcript(transcript)

    def parse(self, text: str, transcript: Transcript) -> tuple[CriterionResult, ...]:
        return validate_output(text, self._agent, self._criteria.criterion_ids, transcript.segment_ids)

    async def evaluate(self, transcript: Transcript, context: AgentContext | None = None) -> AgentResult:
        """One LLM call. LLMError propagates unchanged; AgentOutputError means rejected.
        The caller decides which agents get a context; agents that judge only the transcript get none.
        An agent that requires company data raises AgentConfigError without a context, and returns
        null criteria without an LLM call when no product or availability lookup succeeded."""
        if self._criteria.requires_company_data:
            if context is None:
                raise AgentConfigError(f"agent {self._agent!r} needs company data; pass an AgentContext")
            if not _has_usable_company_data(context):
                return self._no_company_data_result()
        response = await self._llm.generate(
            system=self.build_system(),
            # Without a context, keep the one-argument call that SCRUM-60 overrides were written for.
            prompt=self.build_prompt(transcript) if context is None else self.build_prompt(transcript, context),
            json_schema=output_schema(self._agent, self._criteria.criterion_ids),
        )
        try:
            criteria = self.parse(response.text, transcript)
        except AgentOutputError as exc:
            logger.warning(
                "agent output rejected agent=%s provider=%s model=%s reason=%s",
                self._agent, response.provider, response.model, exc,
            )
            raise
        result = AgentResult(
            agent=self._agent,
            criteria=criteria,
            rubric_version=self._rubric.rubric_version,
            prompt_version=self._prompt.version,
            provider=response.provider,
            model=response.model,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            raw_text=response.text,
        )
        logger.info(
            "agent evaluation agent=%s provider=%s model=%s criteria=%d flagged=%d",
            self._agent, result.provider, result.model, len(criteria), len(result.flagged_criteria),
        )
        return result

    def _no_company_data_result(self) -> AgentResult:
        result = AgentResult(
            agent=self._agent,
            criteria=_null_criteria(self._criteria.criterion_ids),
            rubric_version=self._rubric.rubric_version,
            prompt_version=self._prompt.version,
            provider="none",
            model="none",
            input_tokens=0,
            output_tokens=0,
            raw_text="",
        )
        logger.info("agent skipped agent=%s reason=no_company_data criteria=%d", self._agent, len(result.criteria))
        return result


def _null_criteria(criterion_ids: tuple[str, ...]) -> tuple[CriterionResult, ...]:
    return tuple(
        CriterionResult(criterion_id=cid, score=None, reason=NO_COMPANY_DATA_REASON, evidence_segment_ids=())
        for cid in criterion_ids
    )


def load_agent(
    agent: str, llm: LLMClient, *, rubric: Rubric | None = None, prompts_dir: Path = PROMPTS_DIR
) -> SpecialistAgent:
    rubric = rubric if rubric is not None else load_rubric()
    if agent not in rubric.agents:
        # Checked before the prompt, so an unknown key reports the rubric, not a missing file.
        raise AgentConfigError(f"rubric has no agent {agent!r}")
    return SpecialistAgent(agent, rubric, load_prompt(agent, prompts_dir), llm)
