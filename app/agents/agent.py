"""One generic specialist agent, configured by data (SCRUM-60, approach A).

An agent is its key, its rubric section and its prompt, which all come from the company's
settings. The steps are separate methods, so an agent that later needs its own code logic
can subclass this class and override one step.
"""

import logging
from collections.abc import Sequence

from app.agents.context import AgentContext
from app.agents.errors import AgentConfigError, AgentOutputError
from app.agents.precheck.schema import CustomerError
from app.agents.prompts import (
    PromptTemplate,
    format_context,
    format_customer_errors,
    format_transcript,
    render_system,
)
from app.agents.result import AgentResult, CriterionResult
from app.agents.rubric import Rubric
from app.agents.transcript import Transcript
from app.agents.validation import output_schema, validate_output
from app.llm import LLMClient

logger = logging.getLogger("app.agents")

NO_COMPANY_DATA_REASON = "Şirket verisi alınamadı; değerlendirilemedi."


_PRODUCT_TOOLS = frozenset({"get_product", "get_availability", "get_hotel"})
# The data without which an agent that requires company data has nothing to judge.
_NEEDED_TOOLS = {"procedure": frozenset({"get_procedure"})}


def _has_usable_company_data(agent: str, context: AgentContext) -> bool:
    """At least one lookup of a needed tool succeeded, including the extra lookups: their data
    may still be checkable, and the prompt decides which dates and product it fits."""
    needed = _NEEDED_TOOLS.get(agent, _PRODUCT_TOOLS)
    return any(lookup.status == "ok" and lookup.tool in needed for lookup in context.lookups)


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

    async def evaluate(
        self,
        transcript: Transcript,
        context: AgentContext | None = None,
        customer_errors: Sequence[CustomerError] = (),
    ) -> AgentResult:
        """One LLM call. LLMError propagates unchanged; AgentOutputError means rejected.
        The caller decides which agents get a context; agents that judge only the transcript get none.
        An agent that requires company data raises AgentConfigError without a context, and returns
        null criteria without an LLM call when no lookup it needs succeeded.
        `customer_errors` tells every agent which mistakes are not the representative's."""
        if self._criteria.requires_company_data:
            if context is None:
                raise AgentConfigError(f"agent {self._agent!r} needs company data; pass an AgentContext")
            if not _has_usable_company_data(self._agent, context):
                return self._no_company_data_result()
        # Without a context, keep the one-argument call that SCRUM-60 overrides were written for.
        prompt = self.build_prompt(transcript) if context is None else self.build_prompt(transcript, context)
        if customer_errors:
            prompt += "\n\n" + format_customer_errors(customer_errors)
        response = await self._llm.generate(
            system=self.build_system(),
            prompt=prompt,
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
            system_prompt=self.build_system(),
            user_prompt=prompt,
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
            system_prompt=self.build_system(),
            user_prompt="",
        )
        logger.info("agent skipped agent=%s reason=no_company_data criteria=%d", self._agent, len(result.criteria))
        return result


def _null_criteria(criterion_ids: tuple[str, ...]) -> tuple[CriterionResult, ...]:
    return tuple(
        CriterionResult(criterion_id=cid, score=None, reason=NO_COMPANY_DATA_REASON, evidence_segment_ids=())
        for cid in criterion_ids
    )
