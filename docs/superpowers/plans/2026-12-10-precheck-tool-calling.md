# SCRUM-76 Precheck with Tool Calling Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A precheck that identifies call type, products and stay from a transcript, lets the LLM call three validated and logged hotel tools, backfills missing lookups in code, and selects agents from versioned rules.

**Architecture:** Three layers with a one-way dependency rule:
- `app/tools` holds the async `HotelData` seam, a fixture adapter and the `ToolExecutor`.
- `app/llm` gains tool-message transport: types, `LLMClient.converse`, and the Gemini translation.
- `app/agents` gains the shared tool-loop runner and the precheck package, which import both.

**Tech Stack:** Python 3.12, Pydantic 2, pytest with the anyio plugin, google-genai 3.6.1.

**Spec:** `docs/superpowers/specs/2026-12-10-precheck-tool-calling-design.md`

## Global Constraints
- Branch `task/SCRUM-76`. Every commit message starts with `SCRUM-76: `.
- Git writes need Can's approval (CLAUDE.md): show the commands and the commit message first. Ask once at each piece stop (after Tasks 2, 6 and 9) for that piece's commits.
- Test command, from the `AIP-Service` root: `.venv/Scripts/python -m pytest`. The baseline is 113 passed and 4 deselected; it must stay green after every task.
- Integration tests (`@pytest.mark.integration`) make paid calls. Run them only after Can approves (AC14).
- Never log transcript text, prompts, reasons or raw LLM output (AC15). Rejected tool arguments are logged as field names only.
- `google.genai` is imported only under `app/llm/providers/gemini/` (existing boundary test).
- `app/llm` imports neither `app.tools` nor `app.agents`. `app/tools` imports neither `app.llm` nor `app.agents`.
- No new dependency.
- Limits:
  - `MAX_TOOL_ROUNDS_LIMIT = 3`, `MAX_CALLS_PER_ROUND = 8`, `MAX_NIGHTS = 30`.
  - Call types: `enquiry, booking, date_change, cancellation, complaint`.
  - Agent keys: `communication, product_knowledge, sales, procedure, problem_resolution`.

## Review Focus
1. **The LLM sends tool args that are not an object** (`null`, a list, a string): the executor records `invalid_args` and returns an error result; nothing crashes. Test in Task 2.
2. **Two calls to the same tool in one round, and Gemini gives no call IDs:** results go back in call order, one per call. Test in Task 4.
3. **The transcript says "14–16 Kasım" and no `call_date` is given:** the stay is null, availability is `skipped` and flagged, and `get_product` still runs. Test in Task 8.
4. **The same `product_id` is mentioned twice:** exactly one `get_product` and one availability lookup for it. Test in Task 8.
5. **The final answer is empty text** (the model ignored mode NONE and asked for a tool again): `PrecheckOutputError`, not a crash. Test in Task 8.

---

## Piece 1: Tool layer

### Task 1: Catalog fixture and the async `HotelData` seam

**Files:**
- Create: `app/tools/__init__.py`, `app/tools/hotel_data.py`, `app/tools/data/catalog.json`
- Test: `tests/tools/__init__.py`, `tests/tools/conftest.py` (`anyio_backend` fixture as in `tests/llm/conftest.py`, plus a `hotel` fixture returning `load_fixture()`), `tests/tools/test_hotel_data.py`

**Interfaces:**
- Produces:
  - `class ToolError(Exception)`: an unknown ID or an impossible request. Its message names the ID and never includes transcript text.
  - `ProductSummary(BaseModel, frozen)`: `product_id: str`, `room_name: str`, `rate_plan_name: str`.
  - `class HotelData(Protocol)`, with attributes `company_name: str` and `catalog_version: str`, and these methods:
    - `async list_products() -> tuple[ProductSummary, ...]`
    - `async get_product(product_id: str) -> dict[str, Any]`
    - `async get_availability(product_id: str, arrival: date, departure: date) -> dict[str, Any]`
    - `async get_procedure(call_type: str) -> dict[str, Any]`
  - `class FixtureHotelData` implements the protocol from a catalog dict.
  - `CATALOG_FILE: Path`, and `load_fixture(path: Path = CATALOG_FILE) -> FixtureHotelData`.

- [ ] **Step 1:** Copy `../scrum-28-test/data/catalog.json` to `app/tools/data/catalog.json` and add `"catalog_version": "v1"` as the first key. Change nothing else.
- [ ] **Step 2: Write the failing tests.** All are `@pytest.mark.anyio`:
  - `test_catalog_version_and_company`: `hotel.catalog_version == "v1"` and `hotel.company_name == "Ege Mavi Otel"`.
  - `test_list_products`: product IDs are `["DLX-FLEX", "DLX-NRF", "FAM-FLEX", "STD-FLEX", "STD-NRF"]` when sorted. Each item has non-empty room and rate-plan names.
  - `test_get_product_nrf_discount`: `get_product("DLX-NRF")` has the same keys as SCRUM-28 `_get_product`, and `weekend_price_per_night == 3230`.
  - `test_availability_t01_totals`, from the T01 answer key: `get_availability("DLX-FLEX", date(2026,11,14), date(2026,11,16))["total_price_one_room"] == 7000`, and for `DLX-NRF` it is `5950`. Night 2026-11-14 has `weekend is True`.
  - `test_weekend_not_locale_based`: the source of `app/tools/hotel_data.py` contains no `strftime`. `test_availability_t01_totals` already checks that the Saturday is priced correctly.
  - `test_unknown_ids_raise_tool_error`, parametrized over `get_product("XXX")`, `get_availability("XXX", …)` and `get_procedure("refund")`. Each raises `ToolError`.
  - `test_fixture_satisfies_protocol`: `isinstance(hotel, HotelData)`, with the protocol decorated `@runtime_checkable`.
- [ ] **Step 3:** Run `.venv/Scripts/python -m pytest tests/tools -v`. Expected: FAIL, `ModuleNotFoundError: app.tools`.
- [ ] **Step 4: Implement.**
  - Port the pricing from `scrum-28-test/src/tools.py:82-138`.
  - Find weekend nights by `night.weekday()` against `{"Monday": 0, …, "Sunday": 6}`, mapped from the catalog's `weekend_nights` names. Leave out `strftime("%A")`. The `weekday` field of each night is the English name looked up from that mapping.
  - Date-range and `MAX_NIGHTS` checks live in the tool argument model (Task 2), not here.
- [ ] **Step 5:** Run `.venv/Scripts/python -m pytest -q`. Expected: all pass.
- [ ] **Step 6:** Commit: `SCRUM-76: add hotel data seam and catalog fixture`.

### Task 2: Tool argument models and `ToolExecutor`

**Files:**
- Create: `app/tools/specs.py`, `app/tools/executor.py`; export the public names from `app/tools/__init__.py`.
- Test: `tests/tools/test_specs.py`, `tests/tools/test_executor.py`, `tests/test_import_direction.py`

**Interfaces:**
- Consumes: `HotelData`, `ToolError` (Task 1).
- Produces, in `specs.py`:
  - `GetProductArgs(product_id: str = Field(min_length=1))`.
  - `GetAvailabilityArgs(product_id: str, arrival_date: str, departure_date: str)`. The dates have pattern `^\d{4}-\d{2}-\d{2}$`, and a validator parses them with `date.fromisoformat`. It requires `departure > arrival` and at most `MAX_NIGHTS = 30` nights. It has properties `arrival: date` and `departure: date`.
  - `GetProcedureArgs(call_type: Literal["enquiry", "booking", "date_change", "cancellation", "complaint"])`.
  - Every args model has `extra="forbid"`.
  - `TOOL_DEFS: dict[str, ToolDef]`, where `ToolDef` is a frozen dataclass with `name`, `description` (copied from `scrum-28-test/src/tools.py` `TOOL_SPECS`) and `args_model`.
  - `tool_specs() -> tuple[dict[str, Any], ...]`. Each item is `{"name", "description", "parameters": args_model.model_json_schema()}`.
- Produces, in `executor.py`:
  - `ToolRecord(BaseModel, frozen)` with fields `audit_id: str`, `evaluation_id: str`, `correlation_id: str | None`, `caller: str`, `tool: str`, `args: dict[str, Any]`, `ok: bool`, `data: dict[str, Any] | None`, `error: str | None`, `error_code: Literal["unknown_tool", "invalid_args", "over_round_cap", "tool_error"] | None`, `duration_ms: float`.
  - It has a method `to_llm_response() -> dict`, which returns `{"ok": True, "data": …}` or `{"ok": False, "error": …}`.
  - `class ToolExecutor(hotel: HotelData, *, evaluation_id: str, correlation_id: str | None = None, clock = time.perf_counter)`, with:
    - `async execute(name: str, args: Any, caller: str) -> ToolRecord`
    - `reject(name: str, args: Any, caller: str, code: str, message: str) -> ToolRecord`
    - `records -> tuple[ToolRecord, ...]`
    - `tool_specs() -> tuple[dict, ...]`
  - `audit_id` is `f"{evaluation_id}-{n}"`, where `n` counts records from 1.

- [ ] **Step 1: Write the failing tests.**
  - `test_specs.py`:
    - `test_availability_args_reject` is parametrized over: reversed dates, equal dates, 31 nights, `"14.11.2026"`, an integer timestamp, and an extra key. Each raises `ValidationError`.
    - `test_tool_specs_names` returns exactly the three names, and every `parameters["type"] == "object"`.
  - `test_executor.py`, all anyio:
    - `test_valid_call_runs_and_records`: `ok`, `data["product_id"] == "DLX-NRF"`, `audit_id == "ev1-1"`, `caller == "precheck"`, and `args == {"product_id": "DLX-NRF"}`.
    - `test_unknown_tool_not_dispatched`: a spy `HotelData` records method calls. After `execute("book_room", {"x": "S3 text"}, "precheck")`, the spy saw no call. The record has `error_code == "unknown_tool"`, `tool == "<unknown>"` and `args == {"x": "<redacted>"}`.
    - `test_invalid_args_not_dispatched` is parametrized over `None`, `[]`, `"DLX"` and `{"product_id": ""}`. The spy saw no call, `error_code == "invalid_args"`, and the error text contains no input value.
    - `test_tool_error_recorded`: an unknown `product_id` gives `ok is False` and `error_code == "tool_error"`.
    - `test_reject_over_cap`: `reject("get_product", {...}, "precheck", "over_round_cap", "…")` adds one record with redacted args.
    - `test_log_line_has_ids_no_redacted_values`: uses `caplog` on `app.tools`. Assert that the log contains `evaluation_id=ev1` and `audit_id=`, and that the text `S3 text` never appears.
    - `test_correlation_id_carried`.
  - `tests/test_import_direction.py`: parses `app/llm/**/*.py` and `app/tools/**/*.py` the same way as `tests/llm/test_import_boundary.py`. It asserts that `app/llm` has no `app.tools` or `app.agents` imports and `app/tools` has no `app.llm` or `app.agents` imports. A second test asserts that `app/agents` does import `app.tools` (not vacuous). Mark it `xfail(strict=True)` until Task 5.
- [ ] **Step 2:** Run `.venv/Scripts/python -m pytest tests/tools tests/test_import_direction.py -v`. Expected: FAIL (import errors).
- [ ] **Step 3: Implement.**
  - Validate with `args_model.model_validate(args)` and catch `ValidationError`.
  - Build the error text from `exc.errors(include_input=False)` as `loc: msg` pairs.
  - Redacted args are `{k: "<redacted>" for k in args}` when `args` is a dict, else `{}`.
  - Valid calls are dispatched to the matching `HotelData` method, with dates passed as `date`.
  - Write one INFO log line on logger `app.tools` per record, with these fields: `evaluation_id`, `correlation_id`, `audit_id`, `caller`, `tool`, `ok`, `error_code` and `duration_ms`. For valid calls also log `args` and `result` as JSON with `ensure_ascii=False`.
- [ ] **Step 4:** Run `.venv/Scripts/python -m pytest -q`. Expected: all pass (one xfail).
- [ ] **Step 5:** Commit: `SCRUM-76: add tool argument models and tool executor`.
- [ ] **Piece 1 stop:** Report to Can and ask for commit approval.

## Piece 2: LLM tool messages and the runner

### Task 3: Tool message types and `LLMClient.converse`

**Files:**
- Modify: `app/llm/types.py`, `app/llm/client.py`, `app/llm/__init__.py`.
- Test: `tests/llm/test_client_tools.py`.

**Interfaces:**
- Produces, in `types.py`:
  - `ToolSpec(name: str, description: str, parameters: dict[str, Any])`.
  - `ToolCall(id: str | None = None, name: str, args: Any)`.
  - `AssistantMessage(text: str = "", tool_calls: tuple[ToolCall, ...] = (), provider_state: Any = None)`. `provider_state` is opaque and read only by the adapter that produced it.
  - `ToolResultMessage(call_id: str | None, name: str, response: dict[str, Any])`.
  - `Message = AssistantMessage | ToolResultMessage`.
  - New `LLMRequest` fields, all with defaults: `messages: tuple[Message, ...] = ()`, `tools: tuple[ToolSpec, ...] = ()`, `allow_tool_calls: bool = True`. The conversation is the user `prompt` followed by `messages`.
  - `ProviderOutput` and `LLMResponse` gain `tool_calls: tuple[ToolCall, ...] = ()` and `provider_state: Any = None`.
  - `ProviderOutput.text` defaults to `""`.
  - `LLMResponse.as_message() -> AssistantMessage`.
- Produces, in `client.py`:
  - `async converse(system: str, prompt: str, *, messages: Sequence[Message] = (), tools: Sequence[ToolSpec] = (), allow_tool_calls: bool = True, json_schema: dict | None = None) -> LLMResponse`.
  - `generate(...)` keeps its signature and calls the same private `_send(request)`.
  - The log line gains `tool_calls=%d`.
- `FakeProvider` needs no change: tests queue `ProviderOutput(tool_calls=…)`.

- [ ] **Step 1: Write the failing tests.**
  - `test_converse_passes_messages_and_tools`: the fake records a request with the same `messages`, `tools` and `allow_tool_calls`.
  - `test_tool_call_response_with_empty_text`: a queued `ProviderOutput(text="", tool_calls=(ToolCall(name="get_product", args={"product_id": "DLX-NRF"}),))` comes back as `LLMResponse.tool_calls` with the same call.
  - `test_retry_resends_same_request`: queue `LLMTransientError`, then a tool-call output. The two recorded requests are equal.
  - `test_generate_unchanged`: the existing `generate` behaviour is unaffected. The existing `tests/llm` tests stay green.
  - `test_log_counts_tool_calls`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement the types and `converse`/`_send`. Keep `model_config = ConfigDict(frozen=True)`.
- [ ] **Step 4:** Run `.venv/Scripts/python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `SCRUM-76: carry tool messages through the LLM client`.

### Task 4: Gemini tool translation

**Files:**
- Modify: `app/llm/providers/gemini/adapter.py`.
- Test: `tests/llm/test_gemini_tools.py`, reusing `StubModels` and `make_provider` from `tests/llm/test_gemini_provider.py`. Move them to `tests/llm/gemini_stub.py` if importing across test modules is awkward.

**Interfaces:**
- Consumes: Task 3 types.
- Produces: `GeminiProvider.generate(request)`, which handles tools and messages and keeps its plain behaviour (`contents=request.prompt`) when `messages` and `tools` are empty.

- [ ] **Step 1: Write the failing tests.** Each test builds the SDK response objects with `google.genai.types`.
  - `test_tools_declared_and_afc_disabled`: the config has one `types.Tool` with three `FunctionDeclaration`s, using `parameters_json_schema` equal to the spec's `parameters`. `automatic_function_calling.disable is True`, and `tool_config.function_calling_config.mode` is `AUTO`. It is `NONE` when `allow_tool_calls=False`.
  - `test_function_call_response_parsed`: a candidate whose parts are only a `function_call` gives `ProviderOutput(text="", tool_calls=(ToolCall(id=…, name=…, args=…),))`. `provider_state` is the candidate's `Content`, and no error is raised.
  - `test_thought_parts_excluded_from_text`.
  - `test_no_text_no_calls_is_permanent_error`.
  - `test_history_replays_content_and_results`: a request with `messages = (AssistantMessage(provider_state=<Content>), ToolResultMessage(call_id="c1", …), ToolResultMessage(call_id="c2", …))` sends `contents == [user Content(prompt), <the same Content object>, Content(role="user", parts=[two function_response parts in order, ids c1, c2])]`.
  - `test_results_without_ids_keep_order`.
  - `test_assistant_without_state_rebuilt_from_calls`: a Fake-made `AssistantMessage` with no `provider_state` is rebuilt as `function_call` parts.
  - `test_schema_and_tools_both_set_when_given`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Build results as `types.Part(function_response=types.FunctionResponse(id=…, name=…, response=…))`; `Part.from_function_response` has no `id` in 3.6.1.
  - Text is the joined text of non-`thought` parts of `candidates[0].content.parts`.
  - Group consecutive `ToolResultMessage`s into one user `Content`.
  - The empty-answer check becomes "no text and no tool calls".
- [ ] **Step 4:** Run `.venv/Scripts/python -m pytest -q`. Expected: all pass, including the import-boundary test.
- [ ] **Step 5:** Commit: `SCRUM-76: translate tool calls for Gemini`.

### Task 5: Shared tool-loop runner

**Files:**
- Create: `app/agents/tool_loop.py`.
- Modify: `tests/test_import_direction.py`: remove the `xfail` (this is the first `app/agents` module that imports `app.tools`).
- Test: `tests/agents/test_tool_loop.py`.

**Interfaces:**
- Consumes:
  - `LLMClient.converse`, `ToolSpec`, `ToolResultMessage`, `LLMResponse.as_message()` (Task 3).
  - `ToolExecutor.execute/reject/tool_specs`, `ToolRecord.to_llm_response()` (Task 2).
- Produces:
  - `MAX_TOOL_ROUNDS_LIMIT = 3`, `MAX_CALLS_PER_ROUND = 8`.
  - `LoopUsage(BaseModel, frozen)`: `provider`, `model`, `requests: int`, `input_tokens`, `output_tokens`, `llm_latency_s`, `retries`, `wall_s`.
  - `ToolLoopResult(BaseModel, frozen)`: `text: str`, `rounds: int`, `records: tuple[ToolRecord, ...]`, `usage: LoopUsage`.
  - `async run_tool_loop(llm: LLMClient, executor: ToolExecutor, *, caller: str, system: str, prompt: str, json_schema: dict, max_tool_rounds: int = 3, schema_in_tool_rounds: bool = False, clock = time.perf_counter) -> ToolLoopResult`. It raises `ValueError` when `max_tool_rounds` is outside 0–3.

The control flow is not determined by the signature, so it is fixed here:

```
specs = executor.tool_specs() as ToolSpec, or () when max_tool_rounds == 0
messages = []
for round in 1 .. max_tool_rounds + 1:
    tools_open = round <= max_tool_rounds
    schema = json_schema if (not tools_open or schema_in_tool_rounds or not specs) else None
    resp = await llm.converse(system, prompt, messages=messages, tools=specs,
                              allow_tool_calls=tools_open, json_schema=schema)
    if resp.tool_calls and tools_open:
        results = execute the first MAX_CALLS_PER_ROUND calls in order;
                  reject the rest with code "over_round_cap"
        messages += [resp.as_message(), *ToolResultMessage per call, same order, call_id=call.id]
        continue
    return resp.text (may be ""), rounds = round
```

- [ ] **Step 1: Write the failing tests.** Use `FakeProvider` with a real `ToolExecutor` over `load_fixture()`. All are anyio.
  - `test_no_tool_calls_single_request`: 1 request, `rounds == 1`, no records.
  - `test_one_tool_round_then_answer`: 2 requests. The second request's `messages` carries one `ToolResultMessage` with `response["ok"] is True`.
  - `test_invalid_call_returned_as_error_and_loop_continues`: the first round asks for `book_room`. The second request carries `{"ok": False, …}`, and the final text is returned.
  - `test_round_limit_forces_final_without_tools`: the model asks for tools in every reply. Exactly 4 requests are made; the 4th has `allow_tool_calls=False` and `json_schema` set.
  - `test_per_round_cap`: 10 calls in one reply give 8 `ok` records, 2 `over_round_cap` records, and 10 results in the next request.
  - `test_zero_rounds_no_tools_declared`: `max_tool_rounds=0` gives 1 request with `tools == ()` and the schema set.
  - `test_schema_absent_in_tool_rounds_by_default`.
  - `test_usage_summed`: tokens sum over requests, `requests` counts them, and `wall_s >= llm_latency_s`.
  - `test_invalid_max_rounds`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement `run_tool_loop` per the flow above. The runner knows nothing about the precheck.
- [ ] **Step 4:** Run `.venv/Scripts/python -m pytest -q`. Expected: all pass, and the import-direction tests pass without xfail.
- [ ] **Step 5:** Commit: `SCRUM-76: add shared tool loop runner`.

### Task 6: Live smoke test (paid, Can's approval)

**Files:**
- Test: `tests/integration/test_gemini_tools_live.py`, following the key-skip pattern of `tests/integration/test_gemini_live.py`.

- [ ] **Step 1: Write two `@pytest.mark.integration` tests.** Each uses a real `GeminiProvider` and a real `ToolExecutor`, with the prompt "Use get_product to look up DLX-NRF, then answer with its weekend price as JSON {"price": int}".
  - `test_tool_round_and_continuation`: `run_tool_loop(..., schema_in_tool_rounds=False)` gives at least one `ok` record for `get_product`. The final text parses as JSON with `price == 3230`. This proves the continuation request (thought-signature replay) works.
  - `test_schema_with_tools_combination`: the same with `schema_in_tool_rounds=True`. Record whether Gemini accepts it.
- [ ] **Step 2:** Ask Can for approval, then run `.venv/Scripts/python -m pytest -m integration tests/integration/test_gemini_tools_live.py -v`.
- [ ] **Step 3: Act on the result.**
  - If test 1 fails, stop and use the systematic-debugging skill.
  - If test 2 fails with a 400, keep `schema_in_tool_rounds=False`.
  - If the final no-tools round (`NONE` plus schema) is rejected, apply the spec's fallback: the final round sends no tool declarations. Update the spec's Risks section with the observed result.
- [ ] **Step 4:** Commit: `SCRUM-76: check Gemini tool calling against the real API`.
- [ ] **Piece 2 stop:** Report to Can and ask for commit approval.

## Piece 3: Precheck

### Task 7: Rules, precheck output schema and validation

**Files:**
- Create:
  - `app/agents/rules/agent_rules.json`: copied from `../scrum-28-test/config/agent_rules.json`, with the `note` key removed and `"rules_version": "v1"` added.
  - `app/agents/precheck/__init__.py`, `app/agents/precheck/rules.py`, `app/agents/precheck/schema.py`, `app/agents/precheck/validation.py`.
- Modify: `app/agents/errors.py`, adding `class PrecheckOutputError(AgentOutputError)`.
- Test: `tests/agents/precheck/__init__.py`, `tests/agents/precheck/test_rules.py`, `tests/agents/precheck/test_validation.py`.

**Interfaces:**
- Produces, in `rules.py`:
  - `CALL_TYPES: tuple[str, ...]` and `AGENT_KEYS: tuple[str, ...]` (Global Constraints).
  - `AgentRules(BaseModel, frozen)`: `rules_version: str`, `agents_by_call_type: dict[str, tuple[str, ...]]`. It validates that every call type is present and every agent key is in `AGENT_KEYS`; it does not check against the rubric.
  - `select_agents(call_type: str | None) -> tuple[str, ...]`.
  - `RULES_FILE`, and `load_rules(path=RULES_FILE) -> AgentRules`.
- Produces, in `schema.py`:
  - `ProductMatch(mention: str, product_id: str | None, evidence_segment_ids: tuple[str, ...])`.
  - `Stay(arrival_date: date | None, departure_date: date | None)`.
  - `PrecheckExtraction(call_type: str | None, call_type_evidence_segment_ids: tuple[str, ...], products: tuple[ProductMatch, ...], stay: Stay, flags: tuple[str, ...])`.
  - `precheck_output_schema(product_ids: Sequence[str]) -> dict`: a flat provider schema. `call_type` is `anyOf` the string enum of 5 or null. `product_id` is `anyOf` the string enum of catalog IDs or null. All fields are required.
- Produces, in `validation.py`: `validate_extraction(text: str, *, segment_ids: Set[str], product_ids: Set[str]) -> PrecheckExtraction`. It raises `PrecheckOutputError` for a structural failure.

- [ ] **Step 1: Write the failing tests.**
  - `test_rules.py`:
    - `test_load_v1`: `rules_version == "v1"`, and `select_agents("cancellation")` does not contain `"sales"`.
    - `test_null_call_type_selects_none`: `select_agents(None) == ()`.
    - `test_unknown_agent_key_rejected`.
    - `test_missing_call_type_rejected`.
    - `test_keys_not_checked_against_rubric`: `product_knowledge` is accepted although `rubric.json` lacks it.
  - `test_validation.py`, with `segment_ids={"S1", "S2", "S3"}` and catalog IDs. The rejected cases, each raising `PrecheckOutputError`, are: not JSON, a top level that is not an object, a missing `products`, `products` that is not a list, a product that is not an object, and `stay` that is not an object. The flagged cases:
    - `call_type: "refund"` gives `call_type is None` and a flag.
    - Unknown `product_id: "XXX"` gives `None` and a flag.
    - An evidence ID `"S99"` is dropped and flagged.
    - A product whose only evidence is `"S99"` is removed from `products`, and a flag names its mention.
    - A call type with no valid evidence is flagged.
    - `arrival_date: "14.11.2026"` gives both dates `None` and a flag.
    - `departure <= arrival` gives both dates `None` and a flag.
    - Valid T01-style output passes through unchanged, with `flags == ()`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Implement, following the two-level pattern of `app/agents/validation.py`. Messages name fields and IDs, never transcript text.
- [ ] **Step 4:** Run `.venv/Scripts/python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `SCRUM-76: add agent rules and precheck output validation`.

### Task 8: Precheck run, backfill and result

**Files:**
- Create:
  - `app/agents/precheck/prompts/precheck.md`: adapted from `../scrum-28-test/prompts/precheck.md`, with placeholders `{{COMPANY}}`, `{{PRODUCT_INDEX}}` and `{{CALL_DATE}}`. Add one line saying the tools may be used to check a product before mapping it. For `date_change`, the stay is the new dates; if it is unclear which range applies, use null.
  - `app/agents/precheck/backfill.py`, `app/agents/precheck/precheck.py`.
- Modify:
  - `app/config.py`: add `precheck_max_tool_rounds: int = Field(default=3, ge=0, le=3)`, and add `PRECHECK_MAX_TOOL_ROUNDS=3` to `.env.example`.
  - `app/agents/precheck/__init__.py`: export the public names.
- Test: `tests/agents/precheck/test_backfill.py`, `tests/agents/precheck/test_precheck.py`.

**Interfaces:**
- Consumes: `run_tool_loop` (Task 5), `ToolExecutor` and `HotelData` (Tasks 1–2), `validate_extraction`, `precheck_output_schema`, `AgentRules` (Task 7), `Transcript`, `format_transcript`.
- Produces, in `backfill.py`:
  - `Lookup(BaseModel, frozen)`: `tool: str`, `args: dict`, `status: Literal["ok", "failed", "skipped"]`, `data: dict | None`, `error: str | None`, `audit_id: str | None`. Availability lookups carry `product_id`, `arrival_date` and `departure_date` in `args`.
  - `CompanyData(products: tuple[Lookup, ...], availability: tuple[Lookup, ...], procedure: Lookup | None)`.
  - `async backfill(extraction: PrecheckExtraction, executor: ToolExecutor) -> tuple[CompanyData, tuple[Lookup, ...], tuple[str, ...]]`, returning company data, extra lookups and flags.
- Produces, in `precheck.py`:
  - `PrecheckResult(BaseModel, frozen)`. Its fields are `evaluation_id`, `correlation_id`, `call_type`, `call_type_evidence_segment_ids`, `products`, `stay`, `company_data`, `extra_lookups`, `selected_agents`, `flags`, `tool_calls: tuple[ToolRecord, ...]`, `catalog_version`, `rules_version`, `prompt_version`, `provider`, `model`, `usage: LoopUsage`, `rounds` and `raw_text`.
  - `class Precheck(llm: LLMClient, hotel: HotelData, rules: AgentRules, *, max_tool_rounds: int = 3, prompt_path: Path = …)`.
  - `async run(transcript: Transcript, *, call_date: date | None = None, correlation_id: str | None = None) -> PrecheckResult`.
  - `build_precheck(llm: LLMClient, settings: Settings) -> Precheck`: the composition root that loads the fixture and the rules.

The backfill rules come from the spec:
- The successful records already in `executor.records` are keyed by `(tool, canonical JSON of args)` and reused.
- `get_product` runs once per distinct non-null `product_id`.
- `get_availability` runs once per distinct `product_id` when both stay dates are set; otherwise it is `skipped` with a flag.
- `get_procedure` runs when `call_type` is set.
- Each missing lookup gets at most one `execute(..., caller="precheck:backfill")`.
- A failed lookup has status `failed` and adds a flag.
- Successful LLM records that match no mandatory lookup become `extra_lookups`.
- At the agent-selection call site, add a comment: `# Null call type selects no agents (Can, 2026-12-10, provisional): see docs/superpowers/specs/2026-12-10-precheck-tool-calling-design.md`.

- [ ] **Step 1: Write the failing tests.**
  - `test_backfill.py`, all anyio, using a real executor:
    - `test_backfills_missing_lookups_once`.
    - `test_reuses_llm_lookup_with_same_args`: no new record is created.
    - `test_duplicate_product_ids_one_lookup` (Review Focus 4).
    - `test_no_dates_skips_availability_but_gets_product` (Review Focus 3).
    - `test_null_call_type_no_procedure`.
    - `test_extra_lookups_for_other_dates`: an LLM availability for 14–15 alongside a final stay of 14–16 ends up in `extra_lookups`, and `company_data.availability` has the 14–16 entry.
    - `test_failed_lookup_flagged`.
    - `test_audit_ids_linked`.
  - `test_precheck.py`, using a Fake LLM. These cover the card's required cases:
    - `test_valid_output`: T01-like transcript and output, with `call_date=date(2026,11,3)`. `call_type == "booking"`, products `DLX-FLEX` and `DLX-NRF`, `selected_agents == rules.select_agents("booking")`, and the versions are set.
    - `test_invalid_json_rejected`: raises `PrecheckOutputError`.
    - `test_unknown_call_type`: `call_type is None`, a flag is set, and `selected_agents == ()`.
    - `test_unknown_product_id`: `product_id is None` and a flag is set.
    - `test_failed_tool_call`: the Fake asks for `get_product("XXX")` and then answers. The record has `error_code == "tool_error"`, and the run completes.
    - `test_empty_final_text_rejected` (Review Focus 5).
    - `test_prompt_has_no_unfilled_placeholders`.
    - `test_transcript_text_not_logged`: uses `caplog` over `app.*`.
    - `test_max_tool_rounds_zero`: the Fake sees `tools == ()`, and backfill still fills `company_data`.
    - `test_build_precheck_uses_setting`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - The system prompt is the rendered template. `{{PRODUCT_INDEX}}` gets one line per product: `- DLX-NRF: <room name>, <rate plan name>`. `{{CALL_DATE}}` is the ISO date, or `unknown`.
  - The user prompt is `format_transcript(transcript)`.
  - The prompt version is `precheck@<sha256[:12]>` over the template.
  - `evaluation_id` is `uuid4().hex`.
- [ ] **Step 4:** Run `.venv/Scripts/python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: `SCRUM-76: add precheck run with backfill and agent selection`.

### Task 9: Report on the 8 SCRUM-28 transcripts (paid, Can's approval)

**Files:**
- Create: `scripts/precheck_report.py`, `docs/reports/` (the output).
- Test: `tests/test_precheck_report.py`, which covers only the scoring function.

**Interfaces:**
- Produces:
  - `score_call(result: PrecheckResult | None, expected_call_type: str, expected_products: Sequence[str]) -> CallScore`, where `CallScore` has `call_type_ok`, `products_ok` and `both_ok`. `None` means the precheck was rejected or failed, and it counts as all false.
  - `main()`. It reads `../scrum-28-test/data/transcripts/T01..T08.json` (path overridable with `--data`). It fails if any of the 8 IDs is missing. It passes `call_date` from each file and runs `Precheck` with `Settings()`. It writes `docs/reports/2026-12-xx-precheck-scrum28.md` with:
    - per-call rows;
    - totals for call type, product set and both;
    - flags, LLM vs backfill record counts, requests and tokens;
    - model, prompt, catalog and rules versions.

- [ ] **Step 1: Write the failing test.** `test_score_call` is parametrized over: exact match; same set in a different order; a missing product; a wrong call type; and `None`.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Implement `score_call` and `main`. Product sets are compared as sets of non-null IDs.
- [ ] **Step 4:** Run `.venv/Scripts/python -m pytest -q`. Expected: all pass.
- [ ] **Step 5:** Ask Can for approval, then run `LLM_PROVIDER=gemini .venv/Scripts/python scripts/precheck_report.py`. Show the totals table to Can.
- [ ] **Step 6:** Commit the script, the test and the report: `SCRUM-76: report precheck results on the SCRUM-28 transcripts`.
- [ ] **Piece 3 stop:** Report to Can, ask for commit approval, then run verification-before-completion and security-audit before any PR.
