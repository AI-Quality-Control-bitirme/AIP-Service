# SCRUM-60: Agent foundation and communication agent – design

Date: 2026-11-29 · Card: SCRUM-60 · Branch: `task/SCRUM-60` (stacked on `task/SCRUM-59` until PR #2 is merged)

## Intent
The SoW splits the evaluation into a precheck and five specialist agents (§2.3, UC07). Each agent returns, per criterion, a 0–5 score or null, a reason and transcript evidence; the backend validates every result and never passes on a malformed one (UC08, AC07). This card builds the part all five agents share — transcript and result schemas, a versioned rubric, prompt rendering, output validation — and the first agent, communication (COM1 Greeting, COM2 Politeness and clarity, COM3 Closing), on top of it. The other four agents should then need only a prompt file and rubric criteria.

## Goals
- Transcript schema: `call_id` and segments (`segment_id`, `speaker` = `representative` | `customer`, `start`, `end`, `text`). Other speaker labels are rejected with a clear error.
- A minimal versioned rubric file with the communication criteria from SCRUM-28 (`draft-0.1`). The prompt is built from it; criteria are not written into the prompt.
- One generic agent class, configured by an agent key, its rubric section and a prompt template file.
- The agent calls the LLM through the SCRUM-59 `LLMClient` with a JSON schema for structured output.
- Every LLM response is validated. Structural failures reject the result; per-criterion failures flag that criterion.
- The result records rubric version, prompt version, provider and model identifier, and token usage.
- Unit tests with valid and invalid JSON fixtures and the SCRUM-59 fake provider; one integration test with a real Gemini call on a sample transcript.

## Non-goals
Precheck data and tool calls (SCRUM-76), the other four agents, the weighted overall score, coverage and the review-required flag (UC08 scoring, later), an HTTP endpoint or job pipeline, storing results, per-call-type agent selection, weights, editing the rubric from the Panel, asking the LLM again after an invalid answer.

## Anti-goals
- A flagged or malformed criterion that still carries a usable score.
- Transcript text or reasons in logs (AC15; transcripts are personal data).
- Paid API calls in unit tests (AC14).
- Criteria text hard-coded in Python or in the prompt template.

## Approaches
- **A. One generic agent class configured by data (chosen).** `SpecialistAgent(key, rubric section, prompt template)`. The communication agent is the key `communication`, `prompts/communication.md` and the COM criteria. Evidence from SCRUM-28: all five agent prompts have identical inputs and the same tool set, and one `run_agent` function ran all of them; they differ only in prompt text and criteria. The steps (build prompt, call LLM, parse and validate) are separate methods, so a later agent that needs its own code logic can become a subclass.
- **B. Abstract base class and one subclass per agent.** Room for per-agent behaviour, but today each subclass would be nearly empty, and agent keys from a rules file would need a separate key-to-class registry.

Can chose A on 2026-11-29 after a side-by-side comparison. The only scenario found that favours B is a procedure agent that checks mandatory steps in code; that is decided on its own card.

## Decisions
- **Invalid output (Can, 2026-11-29): reject structure, flag criteria.**
  - **Rejected** (raises `AgentOutputError`, no result): text is not valid JSON; top level is not an object; `agent` differs from the agent key; `criteria` is not a list; an item is not an object or has no string `criterion_id`; a criterion is missing, unexpected or duplicated.
  - **Flagged** (that criterion only): `score` is not an integer 0–5 or null (booleans and floats count as invalid); `reason` is missing, not a string, or empty on an assessed criterion; `evidence_segment_ids` is not a list of strings; an assessed criterion has no evidence; an evidence ID is not in the transcript. A flagged criterion gets `score = None`, keeps its reason if it was a string, keeps only the evidence IDs that exist, and lists every problem in `issues`. The result's `flagged` property is true when any criterion has issues.
- **Layout:** `app/agents/` with `transcript.py`, `rubric.py`, `result.py`, `validation.py`, `agent.py`, `errors.py`; data files `app/agents/rubric.json` and `app/agents/prompts/` (`_common_rules.md`, `communication.md`). No new dependency.
- **Rubric file:** same shape as SCRUM-28 `config/criteria.json` (`rubric_version`, `scale`, `agents.<key>.title`, `agents.<key>.criteria[]` with `criterion_id`, `name`, `definition`, `example_fail`), communication only, `rubric_version` stays `draft-0.1`. Loaded into Pydantic models; duplicate criterion IDs are an error.
- **Prompts:** adapted from SCRUM-28 `prompts/agents/communication.md` and `_common_rules.md`. The system text is the rendered template (`{{CRITERIA}}`, `{{COMMON_RULES}}`); the prompt is the transcript, one line per segment as `[S1] (representative) text`, as in SCRUM-28. Lines about precheck data and the `{{COMPANY}}` placeholder are removed until SCRUM-76 provides them.
- **Prompt version:** `"<agent>@<first 12 hex chars of sha256>"` over the agent template and the common rules. It changes whenever the prompt text changes, so it cannot be forgotten.
- **Provider schema:** a small hand-written JSON schema per agent: `agent` (string, enum of the key), `criteria` (array of objects with `criterion_id` (string, enum of the agent's IDs), `score` (integer or null), `reason` (string), `evidence_segment_ids` (array of strings)), all required. Ranges and conditions are checked by our validation only (SCRUM-59 rule: the provider schema enforces shape, our validation enforces rules).
- **Transcript validation:** at least one segment; unique `segment_id`s; `start ≥ 0` and `end ≥ start`; non-empty `segment_id` and `call_id`. Unknown extra fields (for example `call_date`, `representative_id` in the SCRUM-28 files) are ignored, because the Audio Service contract is not fixed yet.
- **Result:** `AgentResult` with `agent`, `criteria` (`CriterionResult`: `criterion_id`, `score`, `reason`, `evidence_segment_ids`, `issues`), `rubric_version`, `prompt_version`, `provider`, `model`, `input_tokens`, `output_tokens`, `raw_text` (the LLM answer as received, so flagged criteria can be inspected and corrections stay separate from the original output).
- **Loading:** `load_agent(key, llm_client)` reads the rubric and the prompt files and returns a `SpecialistAgent`; an unknown key or a missing prompt file raises a clear error. `await agent.evaluate(transcript)` returns an `AgentResult`.
- **Errors:** `LLMError` from the client propagates unchanged; `AgentOutputError` carries the reason for rejection. Neither message contains transcript text.
- **Logging:** one line per evaluation on logger `app.agents`: agent, provider, model, number of flagged criteria. No transcript text, reasons or raw output.
- **Tests:** unit tests with the SCRUM-59 `FakeProvider` and JSON fixture files under `tests/agents/fixtures/` (valid, malformed JSON, score out of range, missing reason, unknown segment ID, plus the other rejected and flagged cases above). The integration test copies `scrum-28-test/data/transcripts/T01.json` (synthetic) into `tests/fixtures/`, is marked `integration`, makes one real Gemini call and asserts the result is not rejected and has no flagged criteria. It runs only with Can's approval.

## Left to the builder
- Exact names of helper functions and test files.
- The wording of error and issue messages, as long as they name the criterion and the problem.
- Whether Gemini's `response_json_schema` accepts `"type": ["integer", "null"]` for `score`; verify against the installed SDK and the integration test, and fall back to `anyOf` if needed.
