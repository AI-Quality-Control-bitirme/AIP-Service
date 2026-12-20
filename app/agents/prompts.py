"""Prompt templates per agent, rendered from the rubric.

The prompt version is a hash of the template and the common rules, so any change to
the prompt text changes the version without anyone having to remember to bump it.
Files are read in text mode, so line endings are "\n" on every OS and the hash is stable.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.agents.errors import AgentConfigError
from app.agents.rubric import AgentRubric
from app.agents.transcript import Transcript

if TYPE_CHECKING:  # context.py imports the precheck, which imports this module
    from app.agents.context import AgentContext

PROMPTS_DIR = Path(__file__).parent / "prompts"
COMMON_RULES_FILE = "_common_rules.md"


@dataclass(frozen=True)
class PromptTemplate:
    agent: str
    text: str
    common_rules: str
    version: str


def load_prompt(agent: str, prompts_dir: Path = PROMPTS_DIR) -> PromptTemplate:
    template_path = prompts_dir / f"{agent}.md"
    if not template_path.is_file():
        raise AgentConfigError(f"no prompt file for agent {agent!r}")
    text = template_path.read_text(encoding="utf-8")
    common_rules = (prompts_dir / COMMON_RULES_FILE).read_text(encoding="utf-8")
    digest = hashlib.sha256((text + "\n" + common_rules).encode("utf-8")).hexdigest()
    return PromptTemplate(agent=agent, text=text, common_rules=common_rules, version=f"{agent}@{digest[:12]}")


def format_criteria(rubric: AgentRubric) -> str:
    return "\n".join(
        f"- {c.criterion_id} ({c.name}): {c.definition} Fail example: {c.example_fail}" for c in rubric.criteria
    )


def render_system(template: PromptTemplate, rubric: AgentRubric) -> str:
    system = template.text.replace("{{CRITERIA}}", format_criteria(rubric)).replace(
        "{{COMMON_RULES}}", template.common_rules
    )
    if "{{" in system:
        raise AgentConfigError(f"unfilled placeholder in prompt for {template.agent}")
    return system


def format_transcript(transcript: Transcript) -> str:
    return "\n".join(f"[{s.segment_id}] ({s.speaker}) {s.text}" for s in transcript.segments)


def _lookup(lookup: dict[str, Any]) -> dict[str, Any]:
    """A lookup as the agent sees it: data only when the lookup succeeded, no audit id or error code."""
    shown = {"tool": lookup["tool"], "args": lookup["args"], "status": lookup["status"]}
    if lookup["status"] == "ok":
        shown["data"] = lookup["data"]
    return shown


def format_context(context: "AgentContext") -> str:
    """The "Company data" section of an agent's user prompt (SCRUM-84)."""
    data = context.model_dump(mode="json")
    company = data["company_data"]
    shown = {
        "call_type": data["call_type"],
        "products": data["products"],
        "stay": data["stay"],
        "company_data": {
            "products": [_lookup(x) for x in company["products"]],
            "availability": [_lookup(x) for x in company["availability"]],
            "procedure": None if company["procedure"] is None else _lookup(company["procedure"]),
        },
        "extra_lookups": [_lookup(x) for x in data["extra_lookups"]],
    }
    return "## Company data\n" + json.dumps(shown, ensure_ascii=False, sort_keys=True, indent=2)
