"""Prompt templates per agent, rendered from the rubric.

The prompt version is a hash of the template and the common rules, so any change to
the prompt text changes the version without anyone having to remember to bump it.
Files are read in text mode, so line endings are "\n" on every OS and the hash is stable.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from app.agents.errors import AgentConfigError
from app.agents.rubric import AgentRubric
from app.agents.transcript import Transcript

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
