"""The call context a specialist agent may receive (SCRUM-84).

AgentContext is the only shape of precheck output that agents see: the call type, the
matched products, the stay, the company data and the extra lookups. Everything else in a
PrecheckResult (raw text, tool records, usage, flags) stays with the precheck.
"""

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
