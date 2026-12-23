"""The call context a specialist agent may receive (SCRUM-84).

AgentContext is the only shape of precheck output that agents see: the call type, the
matched products, the stay, the company data and the extra lookups. Everything else in a
PrecheckResult (raw text, tool records, usage, flags) stays with the precheck.
"""

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from app.agents.precheck.backfill import CompanyData, Lookup
from app.agents.precheck.precheck import PrecheckResult
from app.agents.precheck.schema import ProductMatch, Stay


class AgentContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    call_type: str | None
    products: tuple[ProductMatch, ...]
    stay: Stay
    company_data: CompanyData
    extra_lookups: tuple[Lookup, ...]

    @classmethod
    def from_precheck(cls, result: PrecheckResult) -> "AgentContext":
        """The single seam between the precheck and the agents."""
        return cls(
            call_type=result.call_type,
            products=result.products,
            stay=result.stay,
            company_data=result.company_data,
            extra_lookups=result.extra_lookups,
        )

    @property
    def lookups(self) -> tuple[Lookup, ...]:
        data = self.company_data
        return (
            *data.products, *data.availability, *data.hotels, *((data.procedure,) if data.procedure else ()), *self.extra_lookups,
        )

    def limited_to(self, tools: Sequence[str]) -> "AgentContext":
        """The same call with only the lookups of these tools."""
        data = self.company_data
        return self.model_copy(update={
            "company_data": CompanyData(
                products=tuple(x for x in data.products if x.tool in tools),
                availability=tuple(x for x in data.availability if x.tool in tools),
                hotels=tuple(x for x in data.hotels if x.tool in tools),
                procedure=data.procedure if data.procedure and data.procedure.tool in tools else None,
            ),
            "extra_lookups": tuple(x for x in self.extra_lookups if x.tool in tools),
        })
