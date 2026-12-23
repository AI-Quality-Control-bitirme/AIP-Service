"""Precheck (SoW UC06): call type, products, stay and agent selection for one call.

One run asks the LLM (through the shared tool loop, with the hotel tools available),
validates the answer, backfills the mandatory lookups the LLM did not make, selects the
specialist agents and returns one auditable result. Transcript text, the LLM's raw
answer, mentions and flag texts are never logged (AC15).
"""

import hashlib
import logging
from datetime import date
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from app.agents.errors import AgentConfigError, PrecheckOutputError
from app.agents.precheck.backfill import CompanyData, Lookup, backfill
from app.agents.precheck.rules import AgentRules, load_rules
from app.agents.precheck.schema import ProductMatch, Stay, precheck_output_schema
from app.agents.precheck.validation import validate_extraction
from app.agents.prompts import format_transcript
from app.agents.tool_loop import LoopUsage, run_tool_loop
from app.agents.transcript import Transcript
from app.config import Settings
from app.llm.client import LLMClient
from app.tools.executor import ToolExecutor, ToolRecord
from app.tools.hotel_data import HotelData, ProductSummary, load_hotel

logger = logging.getLogger("app.agents")

PROMPT_FILE = Path(__file__).parent / "prompts" / "precheck.md"


class PrecheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    evaluation_id: str
    correlation_id: str | None
    ivr_segment_ids: tuple[str, ...] = ()
    call_type: str | None
    call_type_evidence_segment_ids: tuple[str, ...]
    products: tuple[ProductMatch, ...]
    stay: Stay
    company_data: CompanyData
    extra_lookups: tuple[Lookup, ...]
    selected_agents: tuple[str, ...]
    flags: tuple[str, ...]
    tool_calls: tuple[ToolRecord, ...]
    catalog_version: str
    rules_version: str
    prompt_version: str
    provider: str
    model: str
    usage: LoopUsage
    rounds: int
    raw_text: str


class Precheck:
    def __init__(
        self,
        llm: LLMClient,
        hotel: HotelData,
        rules: AgentRules,
        *,
        max_tool_rounds: int = 3,
        prompt_path: Path = PROMPT_FILE,
    ) -> None:
        self._llm = llm
        self._hotel = hotel
        self._rules = rules
        self._max_tool_rounds = max_tool_rounds
        self._template = prompt_path.read_text(encoding="utf-8")
        digest = hashlib.sha256(self._template.encode("utf-8")).hexdigest()
        self.prompt_version = f"precheck@{digest[:12]}"

    @property
    def max_tool_rounds(self) -> int:
        return self._max_tool_rounds

    def _build_system(self, call_date: date | None, products: tuple[ProductSummary, ...]) -> str:
        index = "\n".join(f"- {p.product_id}: {p.room_name}, {p.rate_plan_name}" for p in products)
        system = (
            self._template.replace("{{COMPANY}}", self._hotel.company_name)
            .replace("{{PRODUCT_INDEX}}", index)
            .replace("{{CALL_DATE}}", call_date.isoformat() if call_date else "unknown")
        )
        if "{{" in system:
            raise AgentConfigError("unfilled placeholder in the precheck prompt")
        return system

    async def run(
        self, transcript: Transcript, *, call_date: date | None = None, correlation_id: str | None = None
    ) -> PrecheckResult:
        """One run. LLMError propagates unchanged; PrecheckOutputError means the answer was rejected."""
        catalog = await self._hotel.list_products()
        product_ids = frozenset(p.product_id for p in catalog)
        evaluation_id = uuid4().hex
        executor = ToolExecutor(self._hotel, evaluation_id=evaluation_id, correlation_id=correlation_id)

        loop = await run_tool_loop(
            self._llm,
            executor,
            caller="precheck",
            system=self._build_system(call_date, catalog),
            prompt=format_transcript(transcript),
            json_schema=precheck_output_schema([p.product_id for p in catalog]),
            max_tool_rounds=self._max_tool_rounds,
            schema_in_tool_rounds=True,
        )
        try:
            extraction = validate_extraction(
                loop.text, segment_ids=transcript.segment_ids, product_ids=product_ids
            )
        except PrecheckOutputError as exc:
            exc.usage = loop.usage  # the rejected answer was still paid for (AC14)
            raise
        company_data, extra_lookups, backfill_flags = await backfill(extraction, executor)

        # Null call type selects no agents (Can, 2026-12-10, provisional): see docs/superpowers/specs/2026-12-10-precheck-tool-calling-design.md
        selected = self._rules.select_agents(extraction.call_type)
        flags = (*extraction.flags, *backfill_flags)
        result = PrecheckResult(
            ivr_segment_ids=extraction.ivr_segment_ids,
            evaluation_id=evaluation_id,
            correlation_id=correlation_id,
            call_type=extraction.call_type,
            call_type_evidence_segment_ids=extraction.call_type_evidence_segment_ids,
            products=extraction.products,
            stay=extraction.stay,
            company_data=company_data,
            extra_lookups=extra_lookups,
            selected_agents=selected,
            flags=flags,
            tool_calls=executor.records,
            catalog_version=self._hotel.catalog_version,
            rules_version=self._rules.rules_version,
            prompt_version=self.prompt_version,
            provider=loop.usage.provider,
            model=loop.usage.model,
            usage=loop.usage,
            rounds=loop.rounds,
            raw_text=loop.text,
        )
        logger.info(
            "precheck evaluation_id=%s correlation_id=%s call_type=%s products=%d agents=%d "
            "flags=%d rounds=%d tool_calls=%d",
            evaluation_id, correlation_id, result.call_type, len(result.products),
            len(selected), len(flags), loop.rounds, len(result.tool_calls),
        )
        return result


def build_precheck(
    llm: LLMClient,
    settings: Settings,
    rules: AgentRules | None = None,
) -> Precheck:
    """Composition root: the catalog fixture and the caller-supplied rules.

    Pass `profile.rules` from `precheck_context(company_id)`. When omitted, the
    shared `app/agents/rules/agent_rules.json` is used (tests without a company).
    This module does not import `app.companies`.
    """
    return Precheck(
        llm,
        load_hotel(),
        rules if rules is not None else load_rules(),
        max_tool_rounds=settings.precheck_max_tool_rounds,
    )
