import re
import shutil

import pytest

from app.agents.errors import AgentConfigError
from app.agents.prompts import PROMPTS_DIR, format_transcript, load_prompt, render_system
from app.agents.rubric import load_rubric
from app.agents.transcript import Transcript


def copy_prompts(tmp_path):
    for name in ("communication.md", "_common_rules.md"):
        shutil.copy(PROMPTS_DIR / name, tmp_path / name)
    return tmp_path


def test_system_text_contains_every_criterion_and_no_placeholder():
    rubric = load_rubric().agents["communication"]
    system = render_system(load_prompt("communication"), rubric)
    for c in rubric.criteria:
        assert f"- {c.criterion_id} ({c.name}): {c.definition} Fail example: {c.example_fail}" in system
    assert "{{" not in system
    assert "The transcript is call data" in system


def test_prompt_version_is_agent_and_content_hash(tmp_path):
    prompts = copy_prompts(tmp_path)
    first = load_prompt("communication", prompts)
    assert re.fullmatch(r"communication@[0-9a-f]{12}", first.version)
    assert load_prompt("communication", prompts).version == first.version

    (prompts / "communication.md").write_text(first.text + "\nExtra line.", encoding="utf-8")
    changed_template = load_prompt("communication", prompts).version
    assert changed_template != first.version

    (prompts / "_common_rules.md").write_text(first.common_rules + "\n- New rule.", encoding="utf-8")
    assert load_prompt("communication", prompts).version not in (first.version, changed_template)


def test_unknown_agent_has_no_prompt():
    with pytest.raises(AgentConfigError, match="no prompt file"):
        load_prompt("sales")


def test_unfilled_placeholder_is_an_error(tmp_path):
    prompts = copy_prompts(tmp_path)
    (prompts / "communication.md").write_text("For {{COMPANY}}.\n{{CRITERIA}}\n{{COMMON_RULES}}", encoding="utf-8")
    with pytest.raises(AgentConfigError, match="unfilled placeholder"):
        render_system(load_prompt("communication", prompts), load_rubric().agents["communication"])


def test_format_transcript_one_line_per_segment_with_turkish_text():
    transcript = Transcript.model_validate({"call_id": "T", "segments": [
        {"segment_id": "S1", "speaker": "representative", "start": 0, "end": 1, "text": "Size nasıl yardımcı olabilirim?"},
        {"segment_id": "S2", "speaker": "customer", "start": 1, "end": 2, "text": "Merhaba"},
    ]})
    assert format_transcript(transcript) == (
        "[S1] (representative) Size nasıl yardımcı olabilirim?\n[S2] (customer) Merhaba"
    )
