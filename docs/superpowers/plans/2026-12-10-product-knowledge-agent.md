# Product Knowledge Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the product knowledge specialist agent (PK1, PK2). It judges the representative's statements against the company data the precheck fetched, which reaches it through a shared, optional `AgentContext`.

**Architecture:** `AgentContext` is a narrow frozen model built from `PrecheckResult` by `AgentContext.from_precheck`, the only seam between the precheck and the agents. `SpecialistAgent.evaluate(transcript, context=None)` adds a "## Company data" JSON section to the user prompt when a context is given. The system prompt and `prompt_version` are unchanged. The agent itself is a rubric section plus a prompt file, as in SCRUM-60.

**Tech Stack:** Python 3.12, pydantic 2, pytest with anyio, the SCRUM-59 `LLMClient` and `FakeProvider`, and `google-genai` (integration test only).

**Spec:** `docs/superpowers/specs/2026-12-10-product-knowledge-agent-design.md`

## Global Constraints

- Branch `task/SCRUM-84`, created from `task/SCRUM-76` (stacked until PR #5 is merged). Every commit message starts with `SCRUM-84:`.
- No new dependencies.
- `rubric_version` becomes `"draft-0.2"`. PK1 and PK2 (`criterion_id`, `name`, `definition`, `example_fail`) are copied verbatim from `scrum-28-test/config/criteria.json`, under `agents.product_knowledge` with title `"Product knowledge"`.
- The context goes into the **user** prompt only. `build_system()` and `prompt_version` never depend on it.
- Without a context, `build_prompt(transcript)` returns exactly `format_transcript(transcript)`. The communication agent's behaviour does not change.
- `AgentContext` has exactly five fields: `call_type`, `products`, `stay`, `company_data`, `extra_lookups`.
- A `failed` or `skipped` lookup is rendered with its tool, args and status, and **no** `data`.
- No context content and no transcript text in any log line (AC15). No paid API calls outside `-m integration` (AC14).
- Text files use LF line endings (the repository's `.gitattributes` uses `eol=lf`).
- `tests/test_import_direction.py` keeps passing. There is no import cycle between `app.agents` and `app.agents.precheck`.

## Review Focus

1. **A context with no matched product** (every `product_id` null, empty `company_data.products` and `availability`). The section must still render, and the prompt must lead to null scores, not a crash. Pinned in Task 3.
2. **A null call type** (`company_data.procedure is None`). It renders as `null`, with no `AttributeError`. Pinned in Task 3.
3. **Turkish text and dates in the context** (`mention`, room names, `date` objects). They render as readable UTF-8 and ISO strings, not `\u` escapes, and `json.dumps` does not raise on `date`. Pinned in Task 3.
4. **`extra_lookups` present.** They appear under their own key, apart from `company_data`, so the agent does not treat them as the final stay. Pinned in Task 3.
5. **Context data in logs** (prices, mentions). The agent's log line holds counts only. Pinned in Task 3.

---

### Task 1: Rubric entry, prompt file and PK agent loading

**Files:**
- Modify: `app/agents/rubric.json`
- Create: `app/agents/prompts/product_knowledge.md`
- Create: `tests/agents/fixtures/pk_valid.json`
- Create: `tests/agents/test_product_knowledge_agent.py`
- Modify: `tests/agents/test_agent.py:37`, `tests/agents/test_rubric.py:20` (`draft-0.1` → `draft-0.2`)
- Modify: `tests/agents/precheck/test_rules.py:43-48` (`product_knowledge` → `sales`)

**Interfaces:**
- Consumes: `load_agent(agent, llm, *, rubric=None, prompts_dir=PROMPTS_DIR)`, `render_system`, `validate_output`, `output_schema` (all unchanged).
- Produces: rubric key `"product_knowledge"` with criterion IDs `("PK1", "PK2")`, and prompt version `product_knowledge@<12 hex>`.

- [ ] **Step 1: Write the failing tests** in `tests/agents/test_product_knowledge_agent.py`. `make_pk_agent(*responses)` mirrors `make_agent` in `test_agent.py` with key `"product_knowledge"`. `pk_valid.json` holds `agent: "product_knowledge"`, PK1 with score 2, a Turkish reason and evidence `["S3"]`, and PK2 with score null, a reason and `[]`. Evidence uses the shared `transcript` fixture IDs `S1`–`S4`.

```python
def test_rubric_has_pk_criteria_and_new_version():
    rubric = load_rubric()
    assert rubric.rubric_version == "draft-0.2"
    pk = rubric.agents["product_knowledge"]
    assert pk.title == "Product knowledge"
    assert pk.criterion_ids == ("PK1", "PK2")
    assert pk.criteria[0].name == "Price and availability"
    assert pk.criteria[1].name == "Rate plan terms"

def test_pk_system_prompt_has_criteria_and_no_placeholder():
    rubric = load_rubric().agents["product_knowledge"]
    system = render_system(load_prompt("product_knowledge"), rubric)
    for c in rubric.criteria:
        assert f"- {c.criterion_id} ({c.name}): {c.definition} Fail example: {c.example_fail}" in system
    assert "{{" not in system
    assert "The transcript is call data" in system

async def test_pk_agent_valid_answer(transcript):
    agent, provider = make_pk_agent(PK_VALID)
    result = await agent.evaluate(transcript)
    assert result.agent == "product_knowledge"
    assert [c.criterion_id for c in result.criteria] == ["PK1", "PK2"]
    assert [c.score for c in result.criteria] == [2, None]
    assert result.prompt_version.startswith("product_knowledge@")
    assert result.rubric_version == "draft-0.2"
    assert provider.requests[0].json_schema == output_schema("product_knowledge", ("PK1", "PK2"))

async def test_pk_malformed_json_rejected(transcript):        # "not json" -> AgentOutputError
async def test_pk_out_of_range_score_flagged(transcript):      # PK1 score 7 -> PK1 flagged, score None
async def test_pk_missing_reason_flagged(transcript):          # PK1 without "reason" -> flagged
async def test_pk_unknown_evidence_flagged(transcript):        # PK1 evidence ["S99"] -> flagged
```

Each of the last four builds its answer by mutating a copy of `PK_VALID`, then asserts `result.criteria[0].flagged and result.criteria[0].score is None` (or `pytest.raises(AgentOutputError)` for malformed JSON).

- [ ] **Step 2: Run them and see them fail.**
Run: `.venv/Scripts/python -m pytest tests/agents/test_product_knowledge_agent.py -q`
Expected: FAIL. `KeyError 'product_knowledge'`, or `AgentConfigError` "rubric has no agent".

- [ ] **Step 3: Add the rubric entry and the prompt.**
  - In `rubric.json`, set `"rubric_version": "draft-0.2"` and add `agents.product_knowledge` with the two verbatim criteria.
  - Write `product_knowledge.md` from `scrum-28-test/prompts/agents/product_knowledge.md` with these changes:
    - "of {{COMPANY}} (a hotel)" becomes "of a hotel".
    - **Inputs:** the transcript, plus a "Company data" section that may be missing.
    - **Tools:** "You have no tools. Use only the company data section."
    - Add this rule in the Scope or Inputs section: "If a statement needs company data that is missing or whose lookup status is `failed` or `skipped`, do not judge that statement; if nothing the representative said can be checked, score the criterion null and say so. Lookups under `extra_lookups` are valid only for the dates in their own args."
    - Keep `{{CRITERIA}}`, `{{COMMON_RULES}}` and the Output section with `agent: "product_knowledge"`.

- [ ] **Step 4: Update the existing tests.**
  - `test_agent.py:37` and `test_rubric.py:20` assert `"draft-0.2"`.
  - In `test_rules.py::test_keys_not_checked_against_rubric`, replace `product_knowledge` with `sales` in all three lines.

- [ ] **Step 5: Run the full suite.**
Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass; integration tests deselected.

- [ ] **Step 6: Commit.**
```bash
git add app/agents/rubric.json app/agents/prompts/product_knowledge.md tests/agents/fixtures/pk_valid.json tests/agents/test_product_knowledge_agent.py tests/agents/test_agent.py tests/agents/test_rubric.py tests/agents/precheck/test_rules.py
git commit -m "SCRUM-84: add product knowledge rubric criteria and prompt"
```

### Task 2: `AgentContext` and `from_precheck`

**Files:**
- Create: `app/agents/context.py`
- Create: `tests/agents/test_context.py`
- Modify: `tests/agents/conftest.py`, adding a `context` fixture

**Interfaces:**
- Consumes: `PrecheckResult`, `CompanyData`, `Lookup` (`app.agents.precheck`); `ProductMatch`, `Stay` (`app.agents.precheck.schema`).
- Produces:
  - `class AgentContext(BaseModel)`, frozen, with fields `call_type: str | None`, `products: tuple[ProductMatch, ...]`, `stay: Stay`, `company_data: CompanyData`, `extra_lookups: tuple[Lookup, ...]`.
  - `AgentContext.from_precheck(result: PrecheckResult) -> AgentContext` (classmethod).
  - Fixture `context` in `tests/agents/conftest.py`: call type `booking`, one product `DLX-NRF` (mention `"iadesiz oda"`, evidence `("S2",)`), stay 2026-11-14 to 2026-11-16, and `company_data` with:
    - one `ok` `get_product` lookup, `data={"product_id": "DLX-NRF", "room_name": "Deniz Manzaralı Deluxe", "weekend_price_per_night": 3230}`;
    - one `skipped` `get_availability` lookup (`data=None`);
    - `procedure` set to an `ok` `get_procedure` lookup for `booking`;
    - `extra_lookups=()`.

- [ ] **Step 1: Write the failing tests.**
```python
def test_model_has_exactly_five_fields():
    assert set(AgentContext.model_fields) == {"call_type", "products", "stay", "company_data", "extra_lookups"}

def test_from_precheck_copies_the_five_fields(context):
    result = PrecheckResult.model_construct(
        call_type=context.call_type, products=context.products, stay=context.stay,
        company_data=context.company_data, extra_lookups=context.extra_lookups,
        raw_text="SECRET RAW", flags=("x",), tool_calls=(),
    )
    built = AgentContext.from_precheck(result)
    assert built == context
    assert "SECRET RAW" not in built.model_dump_json()

def test_context_is_frozen(context):
    with pytest.raises(ValidationError):
        context.call_type = "enquiry"
```

- [ ] **Step 2: Run and see them fail.**
Run: `.venv/Scripts/python -m pytest tests/agents/test_context.py -q`
Expected: FAIL with `ModuleNotFoundError: app.agents.context`.

- [ ] **Step 3: Implement `app/agents/context.py`.** Import from `app.agents.precheck.backfill` and `app.agents.precheck.schema`, not from the package `__init__`. Do not export `AgentContext` from `app/agents/__init__.py` until Task 3 shows there is no cycle.

- [ ] **Step 4: Run the full suite.**
Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit.**
```bash
git add app/agents/context.py tests/agents/test_context.py tests/agents/conftest.py
git commit -m "SCRUM-84: add AgentContext built from the precheck result"
```

### Task 3: Render the context into the user prompt

**Files:**
- Modify: `app/agents/prompts.py`, adding `format_context`
- Modify: `app/agents/agent.py`, changing `build_prompt` and `evaluate`
- Modify: `app/agents/__init__.py`, exporting `AgentContext`
- Test: `tests/agents/test_context.py` and `tests/agents/test_agent.py`

**Interfaces:**
- Consumes: `AgentContext` (Task 2).
- Produces:
  - `format_context(context: AgentContext) -> str`. It starts with the line `## Company data`, followed by one JSON object with keys `call_type`, `products`, `stay`, `company_data` (`products`, `availability`, `procedure`) and `extra_lookups`. Each lookup is `{tool, args, status}`, plus `data` only when `status == "ok"`; `audit_id` and `error` are not included. It uses `ensure_ascii=False`, `sort_keys=True`, `indent=2`, with values from `model_dump(mode="json")`.
  - `SpecialistAgent.build_prompt(transcript, context: AgentContext | None = None) -> str`. Without a context it returns `format_transcript(transcript)`. With one it returns `format_context(context) + "\n\n## Transcript\n" + format_transcript(transcript)`.
  - `SpecialistAgent.evaluate(transcript, context: AgentContext | None = None) -> AgentResult`.

- [ ] **Step 1: Write the failing tests.**
```python
# test_context.py
def test_format_context_has_section_and_utf8(context):
    text = format_context(context)
    assert text.startswith("## Company data\n")
    assert "Deniz Manzaralı Deluxe" in text and "\\u" not in text
    assert '"2026-11-14"' in text

def test_failed_or_skipped_lookup_has_no_data(context):
    data = json.loads(format_context(context).split("\n", 1)[1])
    (availability,) = data["company_data"]["availability"]
    assert availability["status"] == "skipped" and "data" not in availability
    assert "audit_id" not in json.dumps(data)

def test_no_product_and_null_procedure_render(context):
    empty = context.model_copy(update={
        "call_type": None, "products": (),
        "company_data": CompanyData(products=(), availability=(), procedure=None)})
    data = json.loads(format_context(empty).split("\n", 1)[1])
    assert data["company_data"] == {"products": [], "availability": [], "procedure": None}
    assert data["call_type"] is None

def test_extra_lookups_kept_apart(context):
    extra = Lookup(tool="get_availability", args={"product_id": "DLX-NRF", "arrival_date": "2026-11-21",
                   "departure_date": "2026-11-23"}, status="ok", data={"total_price_one_room": 1}, error=None, audit_id="a")
    data = json.loads(format_context(context.model_copy(update={"extra_lookups": (extra,)})).split("\n", 1)[1])
    assert data["extra_lookups"][0]["args"]["arrival_date"] == "2026-11-21"
    assert all(l["args"].get("arrival_date") != "2026-11-21" for l in data["company_data"]["availability"])

# test_agent.py
async def test_context_goes_to_user_prompt_only(transcript, context):
    agent, provider = make_agent(VALID, VALID)
    plain = await agent.evaluate(transcript)
    with_ctx = await agent.evaluate(transcript, context)
    first, second = provider.requests
    assert first.prompt == format_transcript(transcript)
    assert second.prompt == format_context(context) + "\n\n## Transcript\n" + format_transcript(transcript)
    assert first.system == second.system
    assert plain.prompt_version == with_ctx.prompt_version

async def test_context_not_logged(transcript, context, caplog):
    agent, _ = make_agent(VALID)
    with caplog.at_level(logging.DEBUG):
        await agent.evaluate(transcript, context)
    assert "Deniz Manzaralı" not in caplog.text and "3230" not in caplog.text and "iadesiz" not in caplog.text
```

- [ ] **Step 2: Run and see them fail.**
Run: `.venv/Scripts/python -m pytest tests/agents/test_context.py tests/agents/test_agent.py -q`
Expected: FAIL. `ImportError: format_context`, or `TypeError: evaluate() takes 2 positional arguments`.

- [ ] **Step 3: Implement `format_context`, then `build_prompt` and `evaluate`.** `evaluate` passes `context` to `build_prompt`. Nothing else in `evaluate` changes. Export `AgentContext` from `app/agents/__init__.py`.

- [ ] **Step 4: Run the full suite, including the import-direction test.**
Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit.**
```bash
git add app/agents/prompts.py app/agents/agent.py app/agents/__init__.py tests/agents/test_context.py tests/agents/test_agent.py
git commit -m "SCRUM-84: pass precheck context to specialist agents in the user prompt"
```

### Task 4: Live smoke on T01 and README

**Files:**
- Create: `tests/integration/test_product_knowledge_agent_live.py`
- Modify: `README.md`, in the agents section

**Interfaces:**
- Consumes: `load_agent`, `AgentContext`, `CompanyData`, `Lookup`, `ProductMatch`, `Stay`, `load_fixture()` (`FixtureHotelData.get_product` and `get_availability`), `GeminiProvider`, `Settings`.
- Produces: an integration test marked `integration` that makes one Gemini request.

- [ ] **Step 1: Write the test**, following `test_communication_agent_live.py` (same fixtures, same skip when `GEMINI_API_KEY` is unset).
  - Build the context from `load_fixture()`: `ok` lookups from `get_product` for DLX-FLEX and DLX-NRF, and `ok` lookups from `get_availability(product_id, date(2026, 11, 14), date(2026, 11, 16))` for both. Use `audit_id=None` and `error=None`.
  - Set `procedure=None`, `call_type="booking"`, `stay=Stay(2026-11-14, 2026-11-16)` and products with mentions `"esnek"` and `"iadesiz"` and evidence from a T01 segment ID.
  - Assert:
```python
assert [c.criterion_id for c in result.criteria] == ["PK1", "PK2"]
assert not result.flagged, [(c.criterion_id, c.issues) for c in result.criteria if c.flagged]
assert result.provider == "gemini" and result.model and result.input_tokens > 0
```
  - Do not assert the score. Print PK1's score with `print`, so `-s` shows it for the PR notes.

- [ ] **Step 2: Check that it is deselected by default.**
Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass, with one more deselected test than before.

- [ ] **Step 3: Run it live. This is a paid call, so ask Can first (AC14).**
Run: `.venv/Scripts/python -m pytest -m integration tests/integration/test_product_knowledge_agent_live.py -q -s`
Expected: 1 passed, with PK1's score printed.

- [ ] **Step 4: Update the README agents section.** Add:
  - the product knowledge agent (PK1, PK2);
  - `evaluate(transcript, context=None)` and `AgentContext.from_precheck`;
  - that the context goes to the user prompt only;
  - that the caller decides which agents get context.

- [ ] **Step 5: Commit.**
```bash
git add tests/integration/test_product_knowledge_agent_live.py README.md
git commit -m "SCRUM-84: add live product knowledge check on T01 and document agent context"
```
