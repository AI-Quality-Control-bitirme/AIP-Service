"""Precheck (SoW UC06): call type, products, stay and agent selection for one call.

One run asks the LLM (through the shared tool loop, with the company tools available),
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
from app.agents.precheck.rules import AgentRules
from app.agents.precheck.schema import (
    CustomerError, PrecheckExtraction, ProductMatch, Stay, TranscriptCorrection, precheck_output_schema,
)
from app.agents.precheck.spelling import (
    catalog_hotel_names, known_names, merge_corrections, names_from_product,
)
from app.agents.precheck.validation import validate_extraction
from app.agents.prompts import format_transcript
from app.agents.tool_loop import LoopUsage, run_tool_loop
from app.llm.types import AssistantMessage, Message
from app.agents.transcript import Transcript
from app.llm.client import LLMClient
from app.tools.executor import ToolExecutor, ToolRecord
from app.tools.catalog import CatalogData, ProductSummary, ToolError

logger = logging.getLogger("app.agents")

PROMPT_FILE = Path(__file__).parent / "prompts" / "precheck.md"


class PrecheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    evaluation_id: str
    correlation_id: str | None
    ivr_segment_ids: tuple[str, ...] = ()
    call_type: str | None
    detected_call_type: str | None = None  # what the AI found, also when a person selected another type
    call_type_evidence_segment_ids: tuple[str, ...]
    products: tuple[ProductMatch, ...]
    stay: Stay
    customer_errors: tuple[CustomerError, ...] = ()
    transcript_corrections: tuple[TranscriptCorrection, ...] = ()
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
    system_prompt: str = ""
    user_prompt: str = ""
    conversation: tuple[dict, ...] = ()


class Precheck:
    def __init__(
        self,
        llm: LLMClient,
        catalog: CatalogData,
        rules: AgentRules,
        *,
        max_tool_rounds: int = 3,
        prompt_path: Path = PROMPT_FILE,
    ) -> None:
        self._llm = llm
        self._catalog = catalog
        self._rules = rules
        self._max_tool_rounds = max_tool_rounds
        self._template = prompt_path.read_text(encoding="utf-8")
        digest = hashlib.sha256(self._template.encode("utf-8")).hexdigest()
        self.prompt_version = f"precheck@{digest[:12]}"

    @property
    def max_tool_rounds(self) -> int:
        return self._max_tool_rounds

    def _build_system(
        self,
        call_date: date | None,
        products: tuple[ProductSummary, ...],
        product_id: str | None = None,
        product_info: str = "not given",
    ) -> str:
        index = "\n".join(
            f"- {p.product_id}: " + ", ".join(filter(None, (p.hotel_name, p.room_name, p.rate_plan_name)))
            for p in products
        )
        system = (
            self._template.replace("{{COMPANY}}", self._catalog.company_name)
            .replace("{{PRODUCT_INDEX}}", index)
            .replace("{{CALL_DATE}}", (call_date or date.today()).isoformat())
            .replace("{{PRODUCT_ID}}", product_id or "not given")
            .replace("{{PRODUCT_INFO}}", product_info)
        )
        if "{{" in system:
            raise AgentConfigError("unfilled placeholder in the precheck prompt")
        return system

    async def _uploaded_product(self, product_id: str | None) -> tuple[str, tuple[str, ...], str | None]:
        if not product_id:
            return "not given", (), None
        try:
            data = await self._catalog.get_product(product_id)
        except ToolError:
            return f"product_id {product_id} (lookup failed)", (), None
        lines = [f"product_id: {product_id}"]
        for key in ("hotel_name", "region", "room_name", "rate_plan_name", "view"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                lines.append(f"{key}: {value.strip()}")
        hotel_name = data.get("hotel_name")
        hotel = hotel_name.strip() if isinstance(hotel_name, str) and hotel_name.strip() else None
        return "\n".join(lines), names_from_product(data), hotel

    async def run(
        self,
        transcript: Transcript,
        *,
        call_date: date | None = None,
        correlation_id: str | None = None,
        product_id: str | None = None,
        call_type: str | None = None,
    ) -> PrecheckResult:
        """One run. LLMError propagates unchanged; PrecheckOutputError means the answer was rejected.

        `call_type`: the type a person selected. It replaces the answer of the AI, which is kept
        in `detected_call_type`.
        """
        catalog = await self._catalog.list_products()
        product_ids = frozenset(p.product_id for p in catalog)
        product_info, product_names, uploaded_hotel = await self._uploaded_product(product_id)
        evaluation_id = uuid4().hex
        executor = ToolExecutor(self._catalog, evaluation_id=evaluation_id, correlation_id=correlation_id)
        system_prompt = self._build_system(call_date, catalog, product_id, product_info)
        user_prompt = format_transcript(transcript)

        loop = await run_tool_loop(
            self._llm,
            executor,
            caller="precheck",
            system=system_prompt,
            prompt=user_prompt,
            json_schema=precheck_output_schema([p.product_id for p in catalog]),
            max_tool_rounds=self._max_tool_rounds,
            schema_in_tool_rounds=True,
        )
        try:
            extraction = validate_extraction(
                loop.text,
                segment_ids=transcript.segment_ids,
                product_ids=product_ids,
                segment_texts={segment.segment_id: segment.text for segment in transcript.segments},
            )
        except PrecheckOutputError as exc:
            exc.usage = loop.usage  # the rejected answer was still paid for (AC14)
            raise
        detected_call_type = extraction.call_type
        if call_type is not None:
            extraction = extraction.model_copy(update={"call_type": call_type})
        extraction, uploaded_flags = _with_uploaded_product(extraction, product_id, product_ids)
        names = known_names(self._catalog.company_name, catalog, product_names)
        uploaded_hotels = ({"hotel_name": uploaded_hotel},) if uploaded_hotel else ()
        corrections = merge_corrections(
            transcript,
            extraction.transcript_corrections,
            names,
            extraction.ivr_segment_ids,
            hotel_names=catalog_hotel_names(catalog, uploaded_hotels),
        )
        extraction = extraction.model_copy(update={"transcript_corrections": corrections})
        company_data, extra_lookups, backfill_flags = await backfill(
            extraction, executor, {p.product_id: p.hotel_id for p in catalog}
        )

        # Null call type selects no agents (Can, 2026-12-10, provisional): see docs/superpowers/specs/2026-12-10-precheck-tool-calling-design.md
        selected = self._rules.select_agents(extraction.call_type)
        flags = (*extraction.flags, *uploaded_flags, *backfill_flags)
        result = PrecheckResult(
            ivr_segment_ids=extraction.ivr_segment_ids,
            evaluation_id=evaluation_id,
            correlation_id=correlation_id,
            call_type=extraction.call_type,
            detected_call_type=detected_call_type,
            call_type_evidence_segment_ids=extraction.call_type_evidence_segment_ids,
            products=extraction.products,
            stay=extraction.stay,
            customer_errors=extraction.customer_errors,
            transcript_corrections=extraction.transcript_corrections,
            company_data=company_data,
            extra_lookups=extra_lookups,
            selected_agents=selected,
            flags=flags,
            tool_calls=executor.records,
            catalog_version=self._catalog.catalog_version,
            rules_version=self._rules.rules_version,
            prompt_version=self.prompt_version,
            provider=loop.usage.provider,
            model=loop.usage.model,
            usage=loop.usage,
            rounds=loop.rounds,
            raw_text=loop.text,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            conversation=_conversation(loop.messages),
        )
        logger.info(
            "precheck evaluation_id=%s correlation_id=%s call_type=%s products=%d agents=%d "
            "flags=%d rounds=%d tool_calls=%d",
            evaluation_id, correlation_id, result.call_type, len(result.products),
            len(selected), len(flags), loop.rounds, len(result.tool_calls),
        )
        return result


def _conversation(messages: tuple[Message, ...]) -> tuple[dict, ...]:
    turns: list[dict] = []
    for message in messages:
        if isinstance(message, AssistantMessage):
            turns.append({
                "role": "assistant",
                "text": message.text,
                "tool_calls": [
                    {"id": call.id, "name": call.name, "args": call.args}
                    for call in message.tool_calls
                ],
            })
            continue
        turns.append({
            "role": "tool",
            "name": message.name,
            "call_id": message.call_id,
            "response": message.response,
        })
    return tuple(turns)


def _with_uploaded_product(
    extraction: PrecheckExtraction, product_id: str | None, product_ids: frozenset[str]
) -> tuple[PrecheckExtraction, tuple[str, ...]]:
    """The upload names the product the tools must look up. Keep any other products the call discussed."""
    if not product_id:
        return extraction, ()
    if product_id not in product_ids:
        return extraction, (f"uploaded product_id {product_id} is not in the catalog",)
    if any(item.product_id == product_id for item in extraction.products):
        products = (
            next(item for item in extraction.products if item.product_id == product_id),
            *(item for item in extraction.products if item.product_id != product_id),
        )
        return extraction.model_copy(update={"products": products}), ()
    uploaded = ProductMatch(mention=product_id, product_id=product_id, evidence_segment_ids=())
    return extraction.model_copy(update={"products": (uploaded, *extraction.products)}), ()

