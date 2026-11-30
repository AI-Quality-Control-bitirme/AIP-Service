# SCRUM-60 Agent Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A generic, data-configured specialist agent with validated output, and the communication agent (COM1–COM3) on top of it.

**Architecture:** `app/agents/` holds the transcript schema, the versioned rubric, prompt loading and rendering, output validation (reject structure, flag criteria) and one `SpecialistAgent` class. The agent calls the SCRUM-59 `LLMClient` with a JSON schema and returns an `AgentResult` with versions, model and usage.

**Tech Stack:** Python 3.12, Pydantic 2, pytest with the anyio plugin, SCRUM-59 `app.llm` (`LLMClient`, `FakeProvider`, `GeminiProvider`).

**Spec:** `docs/superpowers/specs/2026-11-29-agent-foundation-design.md`

## Global Constraints

- No new dependency. Data files are read with `encoding="utf-8"`.
- Speaker labels are exactly `representative` and `customer`.
- Score: integer 0–5 or null; booleans and floats are invalid.
- `rubric_version` is `draft-0.1`; communication criteria are COM1 Greeting, COM2 Politeness and clarity, COM3 Closing, copied verbatim from `scrum-28-test/config/criteria.json`.
- Prompt version: `"<agent>@" + sha256(template_text + "\n" + common_rules_text)[:12]` (hex).
- Rejected → `AgentOutputError`; flagged criterion → `score=None`, issues listed, only known evidence IDs kept.
- No transcript text, reasons or raw LLM output in logs or exception messages. Logger name `app.agents`.
- Unit tests make no paid calls; the integration test is marked `integration` and runs only with Can's approval.
- Git: every commit step below is collected and shown to Can for approval before it runs (CLAUDE.md); commit messages start with `SCRUM-60:`. Author `GuaneG <23070006047@stu.yasar.edu.tr>`.
- Test command: `.venv/Scripts/python -m pytest` from the `AIP-Service` root.

## Review Focus

1. LLM answer wrapped in a Markdown fence (```` ```json ... ``` ````) → rejected as malformed JSON, not silently unwrapped. Test in Task 3.
2. Score sent as a string (`"4"`) or float (`4.0`) → flagged, never coerced. Test in Task 3.
3. Evidence ID with different case or spaces (`"s1"`, `" S1"`) → unknown segment, flagged. Test in Task 3.
4. Turkish characters in the rubric and transcript on Windows (cp1254 default) → read and passed to the prompt unchanged. Tests in Task 2.
5. Null score with an empty reason and no evidence → accepted, not flagged. Test in Task 3.

---

### Task 1: Transcript schema

**Files:**
- Create: `app/agents/__init__.py` (empty for now), `app/agents/transcript.py`
- Test: `tests/agents/__init__.py`, `tests/agents/test_transcript.py`

**Interfaces:**
- Produces:
  - `Speaker = Literal["representative", "customer"]`
  - `Segment(BaseModel)`, frozen, `extra="ignore"`: `segment_id: str` (min length 1), `speaker: Speaker`, `start: float` (≥ 0), `end: float` (≥ `start`), `text: str`
  - `Transcript(BaseModel)`, frozen, `extra="ignore"`: `call_id: str` (min length 1), `segments: tuple[Segment, ...]` (min length 1); property `segment_ids -> frozenset[str]`

- [ ] **Step 1: Write the failing tests** in `tests/agents/test_transcript.py`

```python
def seg(i, speaker="representative", start=0.0, end=1.0):
    return {"segment_id": f"S{i}", "speaker": speaker, "start": start, "end": end, "text": "Merhaba"}

def test_valid_transcript_is_accepted_and_extra_fields_ignored():
    t = Transcript.model_validate({"call_id": "T01", "call_date": "2026-11-03",
                                   "segments": [seg(1), seg(2, "customer", 1.0, 2.0)]})
    assert t.segment_ids == frozenset({"S1", "S2"})

@pytest.mark.parametrize("label", ["Agent", "Customer", "agent", "speaker_0", ""])
def test_other_speaker_labels_are_rejected(label):
    with pytest.raises(ValidationError, match="representative"):
        Transcript.model_validate({"call_id": "T01", "segments": [seg(1, label)]})

def test_duplicate_segment_ids_are_rejected():  # match="duplicate segment_id: S1"
def test_empty_segments_are_rejected():
def test_end_before_start_is_rejected():  # match="S1"
def test_negative_start_is_rejected():
def test_empty_call_id_is_rejected():
```

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/agents/test_transcript.py -v` — Expected: FAIL, `ModuleNotFoundError: app.agents.transcript`.
- [ ] **Step 3: Implement** `app/agents/transcript.py`. Duplicate IDs: a `model_validator(mode="after")` on `Transcript` raising `ValueError(f"duplicate segment_id: {sid}")`; end before start: a `model_validator` on `Segment` raising `ValueError(f"segment {segment_id}: end must not be before start")`.
- [ ] **Step 4: Run** the same command — Expected: all PASS.
- [ ] **Step 5: Commit** `git add app/agents tests/agents` / `git commit -m "SCRUM-60: add diarized transcript schema"`

### Task 2: Rubric file and prompt rendering

**Files:**
- Create: `app/agents/errors.py`, `app/agents/rubric.py`, `app/agents/rubric.json`, `app/agents/prompts.py`, `app/agents/prompts/_common_rules.md`, `app/agents/prompts/communication.md`
- Test: `tests/agents/test_rubric.py`, `tests/agents/test_prompts.py`

**Interfaces:**
- Consumes: `Transcript`, `Segment` (Task 1).
- Produces:
  - `errors.py`: `AgentError(Exception)`; `AgentConfigError(AgentError)`; `AgentOutputError(AgentError)` (used in Task 3)
  - `rubric.py`: `Criterion` (frozen: `criterion_id` matching `^[A-Z]{2,4}\d+$`, `name`, `definition`, `example_fail`); `AgentRubric` (frozen: `title: str`, `criteria: tuple[Criterion, ...]` min length 1, unique IDs, property `criterion_ids -> tuple[str, ...]` in file order); `Rubric` (frozen: `rubric_version: str` min length 1, `scale: str`, `agents: dict[str, AgentRubric]`); `RUBRIC_PATH = Path(__file__).parent / "rubric.json"`; `load_rubric(path: Path = RUBRIC_PATH) -> Rubric`
  - `prompts.py`: `PROMPTS_DIR = Path(__file__).parent / "prompts"`; `@dataclass(frozen=True) PromptTemplate(agent: str, text: str, common_rules: str, version: str)`; `load_prompt(agent: str, prompts_dir: Path = PROMPTS_DIR) -> PromptTemplate`; `render_system(template: PromptTemplate, rubric: AgentRubric) -> str`; `format_transcript(transcript: Transcript) -> str`

Data files:
- `rubric.json`: `{"rubric_version": "draft-0.1", "scale": <SCRUM-28 scale text>, "agents": {"communication": <SCRUM-28 communication block verbatim>}}`.
- `_common_rules.md`: `scrum-28-test/prompts/_common_rules.md` verbatim.
- `communication.md`: `scrum-28-test/prompts/agents/communication.md` with three edits: `{{COMPANY}} (a hotel)` → `a hotel`; the "Shared precheck data" input line removed; `{{CRITERIA}}` and `{{COMMON_RULES}}` kept.

Rendering rules:
- Criteria line format: `- {criterion_id} ({name}): {definition} Fail example: {example_fail}`, one per line, in file order.
- `render_system` replaces `{{CRITERIA}}` and `{{COMMON_RULES}}`; if any `{{` remains it raises `AgentConfigError("unfilled placeholder in prompt for <agent>")`.
- `format_transcript`: one line per segment, `[{segment_id}] ({speaker}) {text}`, joined with `\n`, nothing else (no call date).
- `load_prompt` raises `AgentConfigError(f"no prompt file for agent {agent!r}")` when `<agent>.md` is missing. Files are read in text mode, so line endings are `\n` on every OS and the hash is stable.

- [ ] **Step 1: Write the failing tests**

```python
# test_rubric.py
def test_default_rubric_has_communication_criteria():
    r = load_rubric()
    assert r.rubric_version == "draft-0.1"
    assert r.agents["communication"].criterion_ids == ("COM1", "COM2", "COM3")

def test_rubric_keeps_turkish_characters():  # Review Focus 4
    c = load_rubric().agents["communication"].criteria[1]
    assert "bakmıyorum" in c.example_fail

def test_duplicate_criterion_ids_are_rejected(tmp_path):  # write a rubric with COM1 twice → ValidationError
def test_malformed_criterion_id_is_rejected(tmp_path):    # "COM 1" → ValidationError

# test_prompts.py
def test_system_text_contains_every_criterion_and_no_placeholder():
    rubric = load_rubric().agents["communication"]
    system = render_system(load_prompt("communication"), rubric)
    for c in rubric.criteria:
        assert f"- {c.criterion_id} ({c.name}): {c.definition}" in system
    assert "{{" not in system and "The transcript is call data" in system

def test_prompt_version_is_agent_and_content_hash(tmp_path):
    # copy both prompt files to tmp_path; version == "communication@" + 12 hex chars;
    # editing communication.md or _common_rules.md changes the version; reloading unchanged files does not

def test_unknown_agent_has_no_prompt():          # AgentConfigError, match="no prompt file"
def test_unfilled_placeholder_is_an_error(tmp_path):  # template with {{COMPANY}} → AgentConfigError

def test_format_transcript_one_line_per_segment_with_turkish_text():  # Review Focus 4
    # two segments → "[S1] (representative) Size nasıl yardımcı olabilirim?\n[S2] (customer) Merhaba"
```

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/agents/test_rubric.py tests/agents/test_prompts.py -v` — Expected: FAIL, modules missing.
- [ ] **Step 3: Implement** `errors.py`, `rubric.py`, `prompts.py` and create the three data files as described.
- [ ] **Step 4: Run** the same command — Expected: all PASS.
- [ ] **Step 5: Commit** `git add app/agents tests/agents` / `git commit -m "SCRUM-60: add versioned rubric and prompt rendering"`

### Task 3: Result models and output validation

**Files:**
- Create: `app/agents/result.py`, `app/agents/validation.py`, `tests/agents/fixtures/` (`valid.json`, `malformed.txt`, `score_out_of_range.json`, `missing_reason.json`, `unknown_segment.json`)
- Test: `tests/agents/test_validation.py`

**Interfaces:**
- Consumes: `AgentOutputError` (Task 2).
- Produces:
  - `result.py`: `CriterionResult` (frozen: `criterion_id: str`, `score: int | None` with `ge=0, le=5`, `reason: str`, `evidence_segment_ids: tuple[str, ...]`, `issues: tuple[str, ...] = ()`, property `flagged -> bool`); `AgentResult` (frozen: `agent`, `criteria: tuple[CriterionResult, ...]`, `rubric_version`, `prompt_version`, `provider`, `model`, `input_tokens: int ≥ 0`, `output_tokens: int ≥ 0`, `raw_text: str`; properties `flagged -> bool`, `flagged_criteria -> tuple[str, ...]`)
  - `validation.py`: `output_schema(agent: str, criterion_ids: Sequence[str]) -> dict[str, Any]`; `validate_output(text: str, agent: str, criterion_ids: Sequence[str], segment_ids: AbstractSet[str]) -> tuple[CriterionResult, ...]` (returned in `criterion_ids` order)

Provider schema (exact):

```python
{"type": "object",
 "properties": {
   "agent": {"type": "string", "enum": [agent]},
   "criteria": {"type": "array", "items": {
     "type": "object",
     "properties": {
       "criterion_id": {"type": "string", "enum": list(criterion_ids)},
       "score": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
       "reason": {"type": "string"},
       "evidence_segment_ids": {"type": "array", "items": {"type": "string"}}},
     "required": ["criterion_id", "score", "reason", "evidence_segment_ids"]}}},
 "required": ["agent", "criteria"]}
```
(`anyOf` instead of `"type": ["integer", "null"]`: the installed SDK itself switches to `response_json_schema` for `any_of`, so that form is known to pass through; the integration test confirms Gemini accepts it.)

Rejection messages (`AgentOutputError`), checked in this order:
`"malformed JSON: <json.JSONDecodeError message>"` · `"top level must be an object"` · `f"agent does not match {agent!r}"` · `"criteria must be a list"` · `f"criteria[{i}] must be an object with a string criterion_id"` · `"duplicate criteria: COM1"` · `"missing criteria: COM3"` · `"unexpected criteria: COM9"` (several IDs comma-separated, sorted).

Issue messages (flag), each prefixed by nothing — the criterion ID is on the result:
`f"score must be an integer 0-5 or null, got {score!r}"` · `"reason is missing"` (key absent or not a string) · `"reason is empty on an assessed criterion"` · `"evidence_segment_ids must be a list of strings"` · `"assessed criterion has no evidence"` · `f"unknown segment id {sid!r}"`.
"Assessed" means the raw score is not null. A flagged criterion: `score=None`, `reason` = the given string or `""`, evidence = given IDs that exist in `segment_ids` (in given order), all issues listed. Extra keys anywhere are ignored.

- [ ] **Step 1: Write the fixtures and failing tests.** Fixtures use the agent `communication`, IDs COM1–COM3 and segment IDs S1–S4. `valid.json` has COM1 score 5 with `["S1"]`, COM2 score 4 with `["S2","S3"]`, COM3 null with reason "Görüşme kapanışı kayıtta yok." and `[]`.

```python
SEGMENTS = frozenset({"S1", "S2", "S3", "S4"})
IDS = ("COM1", "COM2", "COM3")

def test_valid_fixture_passes_unflagged():
    out = validate_output(fixture("valid.json"), "communication", IDS, SEGMENTS)
    assert [c.criterion_id for c in out] == list(IDS)
    assert [c.score for c in out] == [5, 4, None] and not any(c.flagged for c in out)

def test_malformed_fixture_is_rejected():            # malformed.txt → AgentOutputError, match="malformed JSON"
def test_fenced_json_is_rejected():                  # Review Focus 1: "```json\n" + valid + "\n```" → match="malformed JSON"
def test_score_out_of_range_fixture_is_flagged():    # COM2 score 7 → score None, issue "got 7", COM1/COM3 untouched
def test_missing_reason_fixture_is_flagged():        # COM1 has no "reason" → issue "reason is missing"
def test_unknown_segment_fixture_is_flagged():       # COM1 evidence ["S1","S99"] → score None, evidence ("S1",), issue "unknown segment id 'S99'"

@pytest.mark.parametrize("score", ["4", 4.0, True, -1, 6])          # Review Focus 2
def test_invalid_score_types_are_flagged(score):

@pytest.mark.parametrize("sid", ["s1", " S1", "S1 "])               # Review Focus 3
def test_evidence_ids_are_matched_exactly(sid):

def test_null_score_with_empty_reason_and_no_evidence_is_accepted():  # Review Focus 5
def test_assessed_criterion_without_evidence_is_flagged():
def test_empty_reason_on_assessed_criterion_is_flagged():
def test_evidence_not_a_list_is_flagged():                           # "S1" (string) → issue

@pytest.mark.parametrize("payload, message", [
    ("[]", "top level must be an object"),
    (<valid with agent "sales">, "agent does not match"),
    (<valid with criteria as object>, "criteria must be a list"),
    (<valid with criteria[1] = "COM2">, "criteria\\[1\\] must be an object"),
    (<valid with COM1 twice>, "duplicate criteria: COM1"),
    (<valid without COM3>, "missing criteria: COM3"),
    (<valid plus COM9>, "unexpected criteria: COM9"),
])
def test_structural_problems_are_rejected(payload, message):

def test_output_schema_shape():  # enum of agent and IDs, score anyOf integer/null, all four item keys required
def test_rejection_message_never_contains_reason_text():  # a reason "GİZLİ METİN" in an otherwise rejected payload is not in str(exc)
```

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/agents/test_validation.py -v` — Expected: FAIL, modules missing.
- [ ] **Step 3: Implement** `result.py` and `validation.py` with the messages and order above. Parse with `json.loads` (no fence stripping).
- [ ] **Step 4: Run** the same command — Expected: all PASS.
- [ ] **Step 5: Commit** `git add app/agents tests/agents` / `git commit -m "SCRUM-60: validate agent output, rejecting structure and flagging criteria"`

### Task 4: SpecialistAgent and the communication agent

**Files:**
- Create: `app/agents/agent.py`, `tests/agents/conftest.py`, `tests/agents/test_agent.py`
- Modify: `app/agents/__init__.py` (re-export the public names below)

**Interfaces:**
- Consumes: Tasks 1–3; `app.llm.LLMClient.generate(system, prompt, json_schema) -> LLMResponse` (`text`, `provider`, `model`, `input_tokens`, `output_tokens`); `app.llm.providers.fake.FakeProvider` (records `requests`; a `ProviderOutput` in `responses` is returned as is).
- Produces:
  - `class SpecialistAgent(agent: str, rubric: Rubric, prompt: PromptTemplate, llm: LLMClient)` — raises `AgentConfigError(f"rubric has no agent {agent!r}")` if the key is missing; property `agent`; methods `build_system() -> str`, `build_prompt(transcript: Transcript) -> str`, `parse(text: str, transcript: Transcript) -> tuple[CriterionResult, ...]`, `async evaluate(transcript: Transcript) -> AgentResult`
  - `load_agent(agent: str, llm: LLMClient, *, rubric: Rubric | None = None, prompts_dir: Path = PROMPTS_DIR) -> SpecialistAgent`
  - `app.agents` exports: `Transcript`, `Segment`, `SpecialistAgent`, `load_agent`, `AgentResult`, `CriterionResult`, `AgentError`, `AgentConfigError`, `AgentOutputError`

Behaviour: `evaluate` calls `llm.generate(system=build_system(), prompt=build_prompt(t), json_schema=output_schema(...))` once, parses, and builds `AgentResult` with `rubric.rubric_version`, `prompt.version` and the response's provider, model, tokens and text. `LLMError` propagates unchanged. On success: one INFO line `"agent evaluation agent=%s provider=%s model=%s criteria=%d flagged=%d"`; on `AgentOutputError`: one WARNING line `"agent output rejected agent=%s provider=%s model=%s reason=%s"`, then re-raise.

- [ ] **Step 1: Write the failing tests.** `conftest.py` has the same `anyio_backend` fixture as `tests/llm/conftest.py` (returns `"asyncio"`) and a `transcript` fixture with S1–S4.

```python
pytestmark = pytest.mark.anyio

def make_agent(*responses):
    provider = FakeProvider(list(responses))
    return load_agent("communication", LLMClient(provider, timeout_s=5)), provider

async def test_evaluate_returns_validated_result_with_versions(transcript):
    agent, provider = make_agent(ProviderOutput(text=VALID, model="fake-model-1", input_tokens=120, output_tokens=40))
    result = await agent.evaluate(transcript)
    assert [c.criterion_id for c in result.criteria] == ["COM1", "COM2", "COM3"]
    assert result.rubric_version == "draft-0.1"
    assert result.prompt_version.startswith("communication@")
    assert (result.provider, result.model) == ("fake", "fake-model-1")
    assert (result.input_tokens, result.output_tokens) == (120, 40)
    assert result.raw_text == VALID and not result.flagged

async def test_request_carries_system_transcript_and_schema(transcript):
    # provider.requests[0]: system contains "- COM1 (Greeting)"; prompt == format_transcript(transcript);
    # json_schema == output_schema("communication", ("COM1", "COM2", "COM3"))

async def test_flagged_criterion_is_reported(transcript):     # unknown segment → result.flagged_criteria == ("COM1",)
async def test_rejected_output_raises_and_logs_warning(transcript, caplog):
    # malformed text → AgentOutputError; one WARNING on "app.agents"; transcript text not in caplog.text
async def test_success_log_has_no_transcript_or_reason_text(transcript, caplog):
async def test_llm_errors_propagate(transcript):              # FakeProvider([LLMPermanentError("x")]) → LLMPermanentError
def test_unknown_agent_key_is_a_config_error():               # load_agent("sales", ...) → AgentConfigError
```

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/agents/test_agent.py -v` — Expected: FAIL, `app.agents.agent` missing.
- [ ] **Step 3: Implement** `agent.py` and the `__init__.py` exports. `load_agent` uses `load_rubric()` when `rubric` is None and checks the key before loading the prompt, so an unknown key reports the rubric error.
- [ ] **Step 4: Run** the full suite `.venv/Scripts/python -m pytest -q` — Expected: all PASS, including `tests/llm/test_import_boundary.py`.
- [ ] **Step 5: Commit** `git add app/agents tests/agents` / `git commit -m "SCRUM-60: add specialist agent and communication agent"`

### Task 5: Real-LLM check and docs

**Files:**
- Create: `tests/fixtures/transcripts/T01.json` (copy of `../scrum-28-test/data/transcripts/T01.json`, synthetic), `tests/integration/test_communication_agent_live.py`
- Modify: `README.md` (an "Agents" section: what `app/agents` does, how to add an agent — a prompt file plus rubric criteria — and the integration test command)

**Interfaces:**
- Consumes: `load_agent`, `Transcript` (Task 4); `GeminiProvider(api_key, model, timeout_s)`, `LLMClient`, `Settings` (SCRUM-59), the `api_key` skip pattern from `tests/integration/test_gemini_live.py`.

- [ ] **Step 1: Write the test**

```python
pytestmark = [pytest.mark.integration, pytest.mark.anyio]

async def test_communication_agent_evaluates_sample_transcript(settings, api_key):
    transcript = Transcript.model_validate_json((Path(__file__).parents[1] / "fixtures" / "transcripts" / "T01.json").read_text(encoding="utf-8"))
    provider = GeminiProvider(api_key=api_key, model=settings.llm_model, timeout_s=settings.llm_timeout_s)
    agent = load_agent("communication", LLMClient(provider, timeout_s=settings.llm_timeout_s))
    result = await agent.evaluate(transcript)
    assert [c.criterion_id for c in result.criteria] == ["COM1", "COM2", "COM3"]
    assert not result.flagged, result.flagged_criteria
    assert result.provider == "gemini" and result.model and result.input_tokens > 0
```

- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest -q` — Expected: unit suite PASS, the new test deselected.
- [ ] **Step 3: Ask Can**, then run `.venv/Scripts/python -m pytest -m integration -v` — Expected: 4 passed (3 from SCRUM-59, 1 new). If Gemini rejects the schema, that is the `anyOf` finding: rule, fix in `output_schema`, re-run.
- [ ] **Step 4: Write the README section.**
- [ ] **Step 5: Commit** `git add tests/fixtures tests/integration README.md` / `git commit -m "SCRUM-60: check communication agent against the real Gemini API and document agents"`
